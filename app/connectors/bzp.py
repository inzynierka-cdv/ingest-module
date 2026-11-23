import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers
from app.http_client import FetchError


def publication_window(since: datetime | None, lookback_days: int, today: date | None = None) -> tuple[str, str]:
    """Inclusive publication dates. The first run looks back; later runs start at the watermark day."""
    current = today or datetime.now(timezone.utc).date()
    start = since.date() if since is not None else current - timedelta(days=lookback_days)
    if start > current:
        start = current
    return start.isoformat(), current.isoformat()


def bzp_has_more(payload: Any, page_size: int) -> bool:
    return isinstance(payload, list) and len(payload) >= page_size


class BzpConnector:
    """GET /mo-board/api/v1/notice page by page for each configured notice type."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        notice_types = params.get("notice_types") or []
        if not notice_types:
            raise RuntimeError("bzp contract has no params.notice_types")
        date_from, date_to = publication_window(ctx.since, int(params.get("lookback_days", 3)))
        for notice_type in notice_types:
            yield from self._pages(ctx, notice_type, date_from, date_to)

    def _pages(self, ctx: FetchContext, notice_type: str, date_from: str, date_to: str) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        url = ctx.contract.urls["notice"]
        page_size = int(params.get("page_size", 50))
        max_pages = int(params.get("max_pages", 40))
        page = 1
        while page <= max_pages:
            query = {
                "NoticeType": notice_type,
                "PublicationDateFrom": date_from,
                "PublicationDateTo": date_to,
                "PageSize": str(page_size),
                "PageNumber": str(page),
            }
            filename = f"bzp_{notice_type}_page-{page:03d}.json"
            try:
                resp = ctx.http.get(url, params=query)
            except FetchError as exc:
                ctx.fetch_errors.append(FetchFailure(url, filename, str(exc), notice_type))
                return
            yield RawArtifact(
                body=resp.content,
                filename=filename,
                format="json",
                content_type=content_type_from_headers(resp.headers, "json"),
                source_url=str(resp.url),
                dataset=notice_type,
                meta={"page": str(page), "publication_from": date_from, "publication_to": date_to},
            )
            try:
                payload = json.loads(resp.content)
            except ValueError as exc:
                ctx.fetch_errors.append(FetchFailure(url, filename, f"invalid json: {exc}", notice_type))
                return
            if not bzp_has_more(payload, page_size):
                return
            page += 1
        raise RuntimeError(f"bzp {notice_type} stopped at max_pages={max_pages}")
