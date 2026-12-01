import json
from typing import Any, Iterator

from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers
from app.http_client import FetchError


def sedia_has_more(payload: dict[str, Any], page: int, page_size: int) -> bool:
    results = payload.get("results") or []
    if len(results) < page_size:
        return False
    total = payload.get("totalResults")
    if isinstance(total, int) and page * page_size >= total:
        return False
    return True


class SediaConnector:
    """POST the SEDIA search API once per configured query and land every JSON page."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        searches = ctx.contract.params.get("searches", [])
        if not searches:
            raise RuntimeError("sedia contract has no params.searches")
        for search in searches:
            yield from self._search(ctx, search)

    def _search(self, ctx: FetchContext, search: dict[str, Any]) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        dataset = search["dataset"]
        url = ctx.contract.urls["search"]
        page_size = int(params.get("page_size", 50))
        max_pages = int(params.get("max_pages", 200))
        languages = params.get("languages", ["en"])
        sort = params.get("sort", {"field": "startDate", "order": "DESC"})
        page = 1
        while page <= max_pages:
            try:
                resp = ctx.http.post(
                    url,
                    params={
                        "apiKey": params.get("api_key", "SEDIA"),
                        "text": params.get("text", "***"),
                        "pageSize": str(page_size),
                        "pageNumber": str(page),
                    },
                    files={
                        "query": ("query.json", json.dumps(search["query"]), "application/json"),
                        "languages": ("languages.json", json.dumps(languages), "application/json"),
                        "sort": ("sort.json", json.dumps(sort), "application/json"),
                    },
                )
            except FetchError as exc:
                ctx.fetch_errors.append(FetchFailure(url, f"{dataset}_page-{page:03d}.json", str(exc), dataset))
                return
            yield RawArtifact(
                body=resp.content,
                filename=f"{dataset}_page-{page:03d}.json",
                format="json",
                content_type=content_type_from_headers(resp.headers, "json"),
                source_url=str(resp.url),
                dataset=dataset,
                meta={"page": str(page)},
            )
            try:
                payload = json.loads(resp.content)
            except ValueError as exc:
                ctx.fetch_errors.append(FetchFailure(url, f"{dataset}_page-{page:03d}.json", f"invalid json: {exc}", dataset))
                return
            if not isinstance(payload, dict) or not sedia_has_more(payload, page, page_size):
                return
            page += 1
        raise RuntimeError(f"sedia {dataset} stopped at max_pages={max_pages}")
