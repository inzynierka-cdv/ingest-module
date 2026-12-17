"""Land the page of every open call, whatever the site: the description there is what the listings lack.

Which pages to fetch is known only after the loader has parsed the listings (an XLSX row links to a
regional site, a portal item to funduszeunijne.gov.pl), so the loader publishes the list in the bucket
(control/call_page_targets.json) and this connector reads it. Ingest still does no parsing: each page
lands as the HTML the site sent, and the loader turns it into text.
"""

import json
import logging
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

import httpx

from app.config import get_settings
from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers, filename_from_url
from app.http_client import FetchError
from app.robots import RobotsPolicy

log = logging.getLogger(__name__)


class TargetsUnavailable(Exception):
    pass


def read_targets(location: str) -> list[str]:
    """URLs from `gs://bucket/path` or a local JSON file: `{"urls": [...]}`."""
    if location.startswith("gs://"):
        from google.api_core.exceptions import NotFound
        from google.cloud import storage

        bucket_name, _, path = location[len("gs://") :].partition("/")
        try:
            raw = storage.Client(project=get_settings().gcp_project).bucket(bucket_name).blob(path).download_as_bytes()
        except NotFound as exc:
            raise TargetsUnavailable(f"{location} does not exist") from exc
    else:
        file = Path(location)
        if not file.is_file():
            raise TargetsUnavailable(f"{location} does not exist")
        raw = file.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("urls"), list):
        raise ValueError(f"{location}: expected an array of urls")
    urls = data["urls"]
    valid = [url for url in urls if isinstance(url, str) and url.startswith(("http://", "https://")) and _host(url)]
    if urls and not valid:
        raise ValueError(f"{location}: no valid HTTP targets")
    return valid


def targets_location(params: dict[str, Any], override: str | None, default: str) -> str:
    """The env override wins (local runs read a file); otherwise the contract's path in the landing bucket."""
    if override:
        return override
    settings = get_settings()
    template = params.get("targets", default)
    if "{bucket}" in template and not settings.gcs_bucket:
        raise TargetsUnavailable(f"GCS_BUCKET is not set and no local file is given for {template}")
    return template.format(bucket=settings.gcs_bucket)


def robots_policy(ctx: FetchContext) -> RobotsPolicy | None:
    """The robots.txt rules of the sites a run visits; the contract's `robots: false` turns them off."""
    params = ctx.contract.params
    if not params.get("robots", True):
        return None
    return RobotsPolicy(
        ctx.http, get_settings().http_user_agent, max_crawl_delay_s=float(params.get("max_crawl_delay_s", 30))
    )


def page_filename(url: str) -> str:
    name = filename_from_url(url)
    return name if name.lower().endswith((".html", ".htm")) else f"{name}.html"


class CallPagesConnector:
    """GET each target with the validators of the last run; unchanged pages (304) are not landed again."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        try:
            location = targets_location(
                params, get_settings().call_page_targets, "gs://{bucket}/control/call_page_targets.json"
            )
            targets = read_targets(location)
        except TargetsUnavailable as exc:
            # The loader has not published a list yet: nothing to do, and nothing went wrong
            log.warning("call_pages: no targets (%s)", exc)
            ctx.new_cursor.update(ctx.cursor)
            return
        skip_hosts = {host.lower() for host in params.get("skip_hosts", [])}
        max_pages = int(params.get("max_pages", 500))
        urls = [url for url in dict.fromkeys(targets) if _host(url) not in skip_hosts]
        urls = _batch(ctx, urls, max_pages)

        robots = robots_policy(ctx)
        for url in urls:
            host = _host(url)
            if robots is not None:
                refusal = robots.refusal(url)
                if refusal:
                    ctx.fetch_errors.append(FetchFailure(url, page_filename(url), refusal, host))
                    continue
                robots.wait(url)
            try:
                fetched, resp = _get(ctx, url)
            except FetchError as exc:
                ctx.fetch_errors.append(FetchFailure(url, page_filename(url), str(exc), host))
                continue
            if resp is None:
                ctx.not_modified.append(url)
                continue
            content_type = resp.headers.get("content-type", "")
            if "html" not in content_type.lower():
                # A link straight to a PDF or a document: not a page, and not this source's format
                ctx.new_cursor.get("http", {}).pop(fetched, None)
                ctx.fetch_errors.append(FetchFailure(url, page_filename(url), f"not an HTML page: {content_type}", host))
                continue
            yield RawArtifact(
                body=resp.content,
                filename=page_filename(url),
                format="html",
                content_type=content_type_from_headers(resp.headers, "html"),
                # The URL as the loader listed it, not where redirects ended: the loader joins pages on it
                source_url=url,
                dataset=host,
                meta={"final_url": str(resp.url)},
            )


def _get(ctx: FetchContext, url: str) -> tuple[str, httpx.Response | None]:
    """Conditional GET; a plain-http link is tried over https first.

    Listings still link some pages over http, and www.gov.pl resets those connections while serving the
    same page over https. The http URL stays the fallback for sites without TLS.
    """
    if url.startswith("http://"):
        secure = "https://" + url.removeprefix("http://")
        try:
            return secure, ctx.http.get_conditional(secure, ctx.cursor, ctx.new_cursor)
        except FetchError as exc:
            log.info("call_pages: %s failed over https (%s), trying http", url, exc)
    return url, ctx.http.get_conditional(url, ctx.cursor, ctx.new_cursor)


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower()


def _keep_validators(ctx: FetchContext, url: str) -> None:
    """The validators of a URL not fetched in this run; _get stores those of http links under https."""
    previous = ctx.cursor.get("http", {})
    for key in (url, "https://" + url.removeprefix("http://")):
        if key in previous:
            ctx.new_cursor.setdefault("http", {})[key] = previous[key]


def _batch(ctx: FetchContext, urls: list[str], limit: int) -> list[str]:
    """Rotate a capped list, even when every request in the first batch fails."""
    if limit <= 0:
        raise ValueError("target limit must be positive")
    if len(urls) <= limit:
        return urls
    offset = ctx.cursor.get("offset", 0) % len(urls)
    log.warning("%s: %d targets, fetching %d from offset %d", ctx.contract.name, len(urls), limit, offset)
    ctx.new_cursor["offset"] = (offset + limit) % len(urls)
    rotated = urls[offset:] + urls[:offset]
    for deferred in rotated[limit:]:
        _keep_validators(ctx, deferred)
        if deferred in ctx.cursor.get("fetched", {}):
            ctx.new_cursor.setdefault("fetched", {})[deferred] = ctx.cursor["fetched"][deferred]
    return rotated[:limit]
