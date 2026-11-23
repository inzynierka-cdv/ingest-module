import json
from typing import Any, Iterator

from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers
from app.http_client import FetchError


def ted_next_token(payload: dict[str, Any], limit: int) -> str | None:
    """A full page with a token continues. A short page is the end even if a token is still present."""
    notices = payload.get("notices") or []
    if len(notices) < limit:
        return None
    token = payload.get("iterationNextToken")
    return token if isinstance(token, str) and token else None


class TedConnector:
    """POST /v3/notices/search in ITERATION mode and land each raw JSON page."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        url = ctx.contract.urls["search"]
        limit = int(params.get("limit", 100))
        max_pages = int(params.get("max_pages", 50))
        body: dict[str, Any] = {
            "query": params["query"],
            "fields": params.get("fields", []),
            "limit": limit,
            "scope": params.get("scope", "ACTIVE"),
            "paginationMode": "ITERATION",
        }
        page = 1
        while page <= max_pages:
            filename = f"ted_page-{page:03d}.json"
            try:
                resp = ctx.http.post(url, json=body)
            except FetchError as exc:
                ctx.fetch_errors.append(FetchFailure(url, filename, str(exc), "ted"))
                return
            yield RawArtifact(
                body=resp.content,
                filename=filename,
                format="json",
                content_type=content_type_from_headers(resp.headers, "json"),
                source_url=url,
                dataset="ted",
                meta={"page": str(page)},
            )
            try:
                payload = json.loads(resp.content)
            except ValueError as exc:
                ctx.fetch_errors.append(FetchFailure(url, filename, f"invalid json: {exc}", "ted"))
                return
            if not isinstance(payload, dict):
                return
            token = ted_next_token(payload, limit)
            if token is None:
                return
            body["iterationNextToken"] = token
            page += 1
        raise RuntimeError(f"ted stopped at max_pages={max_pages}")
