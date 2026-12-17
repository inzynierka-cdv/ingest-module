import logging
from typing import Iterator
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers, filename_from_url
from app.http_client import FetchError


log = logging.getLogger(__name__)


def discover_xlsx_links(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    links: list[str] = []
    for a in soup.select("a[href]"):
        url = urljoin(base_url, a["href"].strip())
        path = urlparse(url).path.lower()
        if path.endswith((".xls", ".xlsm", ".ods", ".csv", ".zip")):
            log.warning("xlsx: unexpected spreadsheet or archive on index: %s", path)
        if path.endswith(".xlsx") and url not in links:
            links.append(url)
    return links


class MfiprXlsxConnector:
    """funduszeeuropejskie.gov.pl/aktualne-nabory -> every linked .xlsx, downloaded as-is."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        index_url = ctx.contract.urls["index"]
        index = ctx.http.get(index_url)
        if ctx.contract.params.get("save_index_html", True):
            yield RawArtifact(
                body=index.content,
                filename="aktualne-nabory.html",
                format="html",
                content_type=content_type_from_headers(index.headers, "html"),
                source_url=str(index.url),
                dataset="index",
            )

        links = discover_xlsx_links(index.text, str(index.url))
        if not links:
            raise RuntimeError(f"no .xlsx links found on {index_url}; page layout may have changed")

        minimum = int(ctx.contract.params.get("min_workbooks", 1))
        if len(links) < minimum:
            log.warning("xlsx: expected at least %d workbooks, found %d", minimum, len(links))
        for url in links:
            try:
                resp = ctx.http.get_conditional(url, ctx.cursor, ctx.new_cursor)
            except FetchError as exc:
                # The index regularly links files that were already removed (404).
                ctx.fetch_errors.append(FetchFailure(url, filename_from_url(url), str(exc)))
                continue
            if resp is None:
                ctx.not_modified.append(url)
                continue
            yield RawArtifact(
                body=resp.content,
                filename=filename_from_url(url),
                format="xlsx",
                content_type=content_type_from_headers(resp.headers, "xlsx"),
                source_url=url,
                # Rows of a workbook rarely link a page of their own: the loader links them to this one,
                # where a person can see the call, instead of a download of the whole workbook
                meta={"page_url": str(index.url)},
            )
