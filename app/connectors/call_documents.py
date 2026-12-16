"""Land the documents that say who may apply to an open call and on what terms: its regulamin and criteria.

The loader picks them from what the call pages list (control/call_document_targets.json): the regulamin in
force and up to two documents of criteria per call, PDF or DOCX. Ingest does no parsing here either: each
document lands as the file the server sent, and the loader reads its text.

A document seldom changes under its URL. An institution that amends a regulamin publishes the new version as a
new file, which the page then lists and the loader targets. So a URL is fetched once and checked again only after
`refetch_days` (with a conditional GET where the server gives validators), instead of downloading megabytes every
six hours from servers that give none. The dates live in the cursor under `fetched`.
"""

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Iterator

from app.config import get_settings
from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.connectors.call_pages import TargetsUnavailable, _get, _host, read_targets, robots_policy, targets_location
from app.domain.filenames import FORMAT_CONTENT_TYPES, filename_from_url
from app.domain.validation import sniff_document
from app.http_client import FetchError

log = logging.getLogger(__name__)

DEFAULT_TARGETS = "gs://{bucket}/control/call_document_targets.json"


def document_filename(url: str, fmt: str | None) -> str:
    name = filename_from_url(url)
    return name if fmt is None or name.lower().endswith(f".{fmt}") else f"{name}.{fmt}"


class CallDocumentsConnector:
    """GET each target that is due; what the server sends must be a PDF or a DOCX by its own bytes."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        try:
            targets = read_targets(targets_location(params, get_settings().call_document_targets, DEFAULT_TARGETS))
        except TargetsUnavailable as exc:
            # The loader has not published a list yet: nothing to do, and nothing went wrong
            log.warning("call_documents: no targets (%s)", exc)
            return
        skip_hosts = {host.lower() for host in params.get("skip_hosts", [])}
        max_documents = int(params.get("max_documents", 600))
        refetch_after = timedelta(days=int(params.get("refetch_days", 30)))
        today = datetime.now(timezone.utc).date()
        seen = ctx.cursor.get("fetched", {})
        fetched = ctx.new_cursor.setdefault("fetched", {})

        due = []
        for url in dict.fromkeys(targets):
            if _host(url) in skip_hosts:
                continue
            last = _day(seen.get(url))
            if last is not None and today - last < refetch_after:
                # Not due yet: carry what is known about it to the next run
                fetched[url] = seen[url]
                _keep_validators(ctx, url)
                continue
            due.append(url)
        if len(due) > max_documents:
            log.warning("call_documents: %d due, fetching the first %d", len(due), max_documents)
            due = due[:max_documents]

        robots = robots_policy(ctx)
        for url in due:
            host = _host(url)
            if robots is not None:
                refusal = robots.refusal(url)
                if refusal:
                    # Not marked as fetched: asked again next run, when the site's rules may allow it
                    ctx.fetch_errors.append(FetchFailure(url, document_filename(url, None), refusal, host))
                    continue
                robots.wait(url)
            try:
                final_url, resp = _get(ctx, url)
            except FetchError as exc:
                # Retried by the next run: a server that is down now may be up then
                ctx.fetch_errors.append(FetchFailure(url, document_filename(url, None), str(exc), host))
                continue
            fetched[url] = today.isoformat()
            if resp is None:
                ctx.not_modified.append(url)
                continue
            fmt = sniff_document(resp.content)
            reason = None
            if fmt is None or fmt not in ctx.contract.expected_formats:
                # A viewer page, a login page, an archive: the server's answer, asked again only when due
                reason = f"not a PDF or DOCX: {resp.headers.get('content-type', 'no content-type')}"
            elif len(resp.content) > ctx.contract.max_bytes:
                reason = f"{len(resp.content)} bytes, the limit is {ctx.contract.max_bytes}"
            if reason:
                ctx.new_cursor.get("http", {}).pop(final_url, None)
                ctx.fetch_errors.append(FetchFailure(url, document_filename(url, fmt), reason, host))
                continue
            yield RawArtifact(
                body=resp.content,
                filename=document_filename(url, fmt),
                format=fmt,
                # By the bytes: servers send PDFs as application/octet-stream as often as not
                content_type=FORMAT_CONTENT_TYPES[fmt],
                # The URL as the loader listed it: the loader joins the document to the pages that list it on it
                source_url=url,
                dataset=host,
                meta={"final_url": str(resp.url)},
            )


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _keep_validators(ctx: FetchContext, url: str) -> None:
    """The validators of a URL not fetched in this run; _get stores those of http links under https."""
    previous = ctx.cursor.get("http", {})
    for key in (url, "https://" + url.removeprefix("http://")):
        if key in previous:
            ctx.new_cursor.setdefault("http", {})[key] = previous[key]
