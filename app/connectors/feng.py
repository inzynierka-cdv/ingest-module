from typing import Any, Iterator
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers, filename_from_url, safe_filename
from app.http_client import FetchError


def current_document_url(html: str, base_url: str, extension: str = ".xlsx") -> str | None:
    """The current file is the main button[data-url]; older versions are span[data-url]."""
    soup = BeautifulSoup(html, "lxml")
    candidates = soup.select("button[data-url]") + soup.select("[data-url]")
    for el in candidates:
        url = urljoin(base_url, el["data-url"].strip())
        if urlparse(url).path.lower().endswith(extension):
            return url
    return None


class FengConnector:
    """FENG / FENG PAIH schedule pages -> latest XLSX of each configured document."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        documents = ctx.contract.params.get("documents", [])
        if not documents:
            raise RuntimeError("feng contract has no params.documents")
        for doc in documents:
            try:
                yield from self._fetch_document(ctx, doc)
            except (FetchError, LookupError) as exc:
                ctx.fetch_errors.append(FetchFailure(doc["page_url"], doc["dataset"], str(exc), doc["dataset"]))

    def _fetch_document(self, ctx: FetchContext, doc: dict[str, Any]) -> Iterator[RawArtifact]:
        dataset = doc["dataset"]
        page = ctx.http.get(doc["page_url"])
        if ctx.contract.params.get("save_page_html", False):
            yield RawArtifact(
                body=page.content,
                filename=f"{dataset}__page.html",
                format="html",
                content_type=content_type_from_headers(page.headers, "html"),
                source_url=str(page.url),
                dataset=dataset,
            )

        url = current_document_url(page.text, str(page.url), doc.get("extension", ".xlsx"))
        if url is None:
            raise LookupError(f"no downloadable document found on {doc['page_url']}")
        resp = ctx.http.get_conditional(url, ctx.cursor, ctx.new_cursor)
        if resp is None:
            ctx.not_modified.append(url)
            return
        yield RawArtifact(
            body=resp.content,
            filename=f"{dataset}__{safe_filename(filename_from_url(url))}",
            format="xlsx",
            content_type=content_type_from_headers(resp.headers, "xlsx"),
            source_url=url,
            dataset=dataset,
            # The schedule's page, where rows without a link of their own send the user (not the file)
            meta={"page_url": str(page.url)},
        )
