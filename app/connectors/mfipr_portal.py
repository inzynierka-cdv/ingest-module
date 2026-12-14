import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup

from app.connectors.base import FetchContext, RawArtifact
from app.domain.filenames import content_type_from_headers

_PAGE_ID_RE = re.compile(r"var id = '(\d+)'")
_TOTAL_RE = re.compile(r"Dost\S*pne\s+(\d+)\s+og\S*osze")
# "3756=MIRFiszkaFiltryTypBeneficjenta/3757=..." : filter group -> key prefix of its values in the dictionary
_GROUPS_RE = re.compile(r'var arrFilters = "([^"]*)"')
_CLOSE_FILTER_RE = re.compile(r'closeFilterItem\(event,\s*"([^"]*)",\s*"([^"]*)"\)')


def page_signature(html: str) -> tuple[str, ...]:
    """Call links on a result page; used to detect the end of pagination and to count the results."""
    soup = BeautifulSoup(html, "lxml")
    return tuple(dict.fromkeys(a["href"] for a in soup.select("a[href*='/nabory/']")))


def total_results(html: str) -> int | None:
    text = BeautifulSoup(html, "lxml").get_text(" ")
    match = _TOTAL_RE.search(text)
    return int(match.group(1)) if match else None


def filter_prefix(page_html: str, group: str) -> str:
    """The key prefix the search page uses for a filter group ("3756" -> "MIRFiszkaFiltryTypBeneficjenta")."""
    groups = _GROUPS_RE.search(page_html)
    prefixes = dict(part.split("=", 1) for part in (groups.group(1).split("/") if groups else []) if "=" in part)
    prefix = prefixes.get(group)
    if not prefix:
        raise RuntimeError(f"filter group {group} is not on the search page")
    return prefix


def facet_values(page_html: str, prefix: str) -> list[str]:
    """Ids of every value of a filter group, as the search page's filter dictionary lists them.

    The dictionary holds one key per value, the group's prefix followed by the value's id
    ("MIRFiszkaFiltryTypBeneficjenta657"). The loader keys facts on the id; the label each file carries comes from
    its own results headline (`facet_label`).
    """
    values = set(re.findall(rf'"{re.escape(prefix)}(\d+)":', page_html))
    if not values:
        raise RuntimeError(f"filter group {prefix} lists no values on the search page")
    return sorted(values, key=int)


def facet_label(results_html: str, prefix: str) -> str | None:
    """The value's label as the results headline prints it, next to the button that removes the filter."""
    soup = BeautifulSoup(results_html, "lxml")
    for button in soup.select("a.filter-close[onclick]"):
        match = _CLOSE_FILTER_RE.search(str(button["onclick"]))
        if match and match.group(1) == prefix:
            return " ".join(match.group(2).split()) or None
    return None


@dataclass
class _Session:
    token: str
    page_id: str
    referer: str
    html: str


@dataclass
class _Search:
    hash_url: str
    # The responses, page 1 first
    pages: list[Any]
    links: list[str]
    total: int | None

    @property
    def complete(self) -> bool:
        return self.total is not None and len(self.links) == self.total


class MfiprPortalConnector:
    """POST FiltersSurface/GetNabory page by page and land the HTML partials unchanged.

    Out-of-range pages silently return page 1, so pagination stops on a repeated page.

    Without `facets` in the contract one search (`filters`) lands page by page. With `facets` every value of each
    named filter group is a search of its own (`filters` added), and all its pages land together as one file: the
    complete list of calls tagged with that value, which the loader turns into facts (facet harvesting). A value
    with no calls lands nothing. A group lands all or nothing: if any of its searches comes back incomplete, none
    of its files land, so the loader never sees one value's fresh list next to another's missing one.
    """

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        session = self._open(ctx)
        params = ctx.contract.params
        filters = [str(item) for item in params.get("filters", [])]
        facets: list[dict[str, Any]] = params.get("facets") or []
        if not facets:
            yield from self._pages(ctx, session, filters)
            return
        for facet in facets:
            yield from self._facet(ctx, session, filters, facet)

    def _open(self, ctx: FetchContext) -> _Session:
        page_url = ctx.contract.urls["page"]
        # Session cookie + anti-forgery token are required by the surface controller.
        page = ctx.http.get(page_url)
        soup = BeautifulSoup(page.text, "lxml")
        token_input = soup.select_one('form input[name="__RequestVerificationToken"]')
        if token_input is None:
            raise RuntimeError(f"__RequestVerificationToken not found on {page_url}")
        id_match = _PAGE_ID_RE.search(page.text)
        page_id = id_match.group(1) if id_match else str(ctx.contract.params["page_id"])
        return _Session(str(token_input.get("value", "")), page_id, str(page.url), page.text)

    def _pages(self, ctx: FetchContext, session: _Session, filters: list[str]) -> Iterator[RawArtifact]:
        search = self._search(ctx, session, "/".join(filters))
        for page_no, resp in enumerate(search.pages, start=1):
            yield RawArtifact(
                body=resp.content,
                filename=f"getnabory_page-{page_no:03d}.html",
                format="html",
                content_type=content_type_from_headers(resp.headers, "html"),
                source_url=ctx.contract.urls["ajax"],
                meta={"hash_url": _page_hash(search.hash_url, page_no), "page": str(page_no)},
            )

    def _facet(
        self, ctx: FetchContext, session: _Session, filters: list[str], facet: dict[str, Any]
    ) -> Iterator[RawArtifact]:
        group, name = str(facet["group"]), str(facet["name"])
        prefix = filter_prefix(session.html, group)
        skip = {str(value) for value in facet.get("skip_values", [])}
        searches: list[tuple[str, _Search]] = []
        incomplete: list[str] = []
        for value in facet_values(session.html, prefix):
            if value in skip:
                continue
            search = self._search(ctx, session, "/".join([f"{group}={value}", *filters]))
            if search.total == 0 and not search.links:
                continue
            if not search.complete:
                incomplete.append(f"{value} ({len(search.links)} of {search.total})")
                continue
            searches.append((value, search))
        if incomplete:
            raise RuntimeError(f"facet {name} ({group}): incomplete results for {', '.join(incomplete)}; none landed")
        for value, search in searches:
            # One document: the pages one after another, each in a section of its own
            body = "".join(
                f'<section data-page="{page_no}">\n{resp.text}\n</section>\n'
                for page_no, resp in enumerate(search.pages, start=1)
            )
            yield RawArtifact(
                body=f"<!doctype html>\n<html><body>\n{body}</body></html>\n".encode("utf-8"),
                filename=f"getnabory_{group}-{value}.html",
                format="html",
                content_type="text/html; charset=utf-8",
                source_url=ctx.contract.urls["ajax"],
                meta={
                    "hash_url": search.hash_url,
                    "facet": name,
                    "facet_value": value,
                    # Only for people reading the loader's list of unknown values; facts key on the id
                    "facet_label": facet_label(search.pages[0].text, prefix) or "",
                    "pages": str(len(search.pages)),
                    "results": str(search.total),
                },
            )

    def _search(self, ctx: FetchContext, session: _Session, hash_url: str) -> _Search:
        params = ctx.contract.params
        max_pages = int(params.get("max_pages", 100))
        seen: set[tuple[str, ...]] = set()
        pages: list[str] = []
        links: dict[str, None] = {}
        total: int | None = None
        last_page: int | None = None
        for page_no in range(1, max_pages + 1):
            if last_page is not None and page_no > last_page:
                break
            resp = ctx.http.post(
                ctx.contract.urls["ajax"],
                data={
                    "id": session.page_id,
                    "hashUrl": _page_hash(hash_url, page_no),
                    "typeOfDate": params.get("type_of_date", ""),
                    "partialName": params.get("partial_name", "MIRNaboryWnioskow2Items"),
                    "ctResultPagesAlias": params.get("ct_result_pages_alias", "MIRNaboryWnioskow"),
                    "lang": params.get("lang", "pl"),
                    "__RequestVerificationToken": session.token,
                    "reCaptchaToken": "",
                },
                headers={"X-Requested-With": "XMLHttpRequest", "Referer": session.referer},
            )
            signature = page_signature(resp.text)
            if page_no == 1:
                total = total_results(resp.text)
            if not signature or signature in seen:
                break
            seen.add(signature)
            pages.append(resp)
            links.update(dict.fromkeys(signature))
            if page_no == 1 and total is not None:
                last_page = max(1, math.ceil(total / len(signature)))
        return _Search(hash_url, pages, list(links), total)


def _page_hash(hash_url: str, page_no: int) -> str:
    return hash_url if page_no == 1 else f"{hash_url}/strona={page_no}".lstrip("/")
