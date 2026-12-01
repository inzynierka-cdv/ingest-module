from typing import Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.connectors.base import FetchContext, FetchFailure, RawArtifact
from app.domain.filenames import content_type_from_headers, filename_from_url
from app.http_client import FetchError


def title_links(html: str, base_url: str) -> list[str]:
    """gov.pl listings put each article link in div.title. Other anchors are ignored."""
    soup = BeautifulSoup(html, "lxml")
    links: list[str] = []
    for anchor in soup.select("div.title a[href]"):
        url = urljoin(base_url, anchor["href"].strip())
        if url not in links:
            links.append(url)
    return links


class GovplConnector:
    """Land a gov.pl page and, when it is a listing, each div.title article."""

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        pages = ctx.contract.params.get("pages", [])
        if not pages:
            raise RuntimeError("govpl contract has no params.pages")
        follow = bool(ctx.contract.params.get("follow_titles", True))
        save_index = bool(ctx.contract.params.get("save_index_html", True))
        max_links = int(ctx.contract.params.get("max_links", 100))
        for page in pages:
            yield from self._fetch_page(ctx, page, follow, save_index, max_links)

    def _fetch_page(
        self,
        ctx: FetchContext,
        page: dict,
        follow: bool,
        save_index: bool,
        max_links: int,
    ) -> Iterator[RawArtifact]:
        dataset = page["dataset"]
        url = page["url"]
        try:
            resp = ctx.http.get(url)
        except FetchError as exc:
            ctx.fetch_errors.append(FetchFailure(url, f"{dataset}.html", str(exc), dataset))
            return
        if save_index:
            yield RawArtifact(
                body=resp.content,
                filename=f"{dataset}.html",
                format="html",
                content_type=content_type_from_headers(resp.headers, "html"),
                source_url=str(resp.url),
                dataset=dataset,
            )
        if not follow:
            return
        links = title_links(resp.text, str(resp.url))
        if len(links) > max_links:
            raise RuntimeError(f"{url} has {len(links)} title links, limit is {max_links}")
        for link in links:
            try:
                article = ctx.http.get_conditional(link, ctx.cursor, ctx.new_cursor)
            except FetchError as exc:
                ctx.fetch_errors.append(FetchFailure(link, filename_from_url(link), str(exc), dataset))
                continue
            if article is None:
                ctx.not_modified.append(link)
                continue
            yield RawArtifact(
                body=article.content,
                filename=filename_from_url(link),
                format="html",
                content_type=content_type_from_headers(article.headers, "html"),
                source_url=link,
                dataset=dataset,
            )
