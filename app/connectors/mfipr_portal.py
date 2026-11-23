import math
import re
from typing import Iterator

from bs4 import BeautifulSoup

from app.connectors.base import FetchContext, RawArtifact
from app.domain.filenames import content_type_from_headers

_PAGE_ID_RE = re.compile(r"var id = '(\d+)'")
_TOTAL_RE = re.compile(r"Dost\S*pne\s+(\d+)\s+og\S*osze")


def page_signature(html: str) -> tuple[str, ...]:
    """Call links on a result page; used only to detect the end of pagination."""
    soup = BeautifulSoup(html, "lxml")
    return tuple(dict.fromkeys(a["href"] for a in soup.select("a[href*='/nabory/']")))


def total_results(html: str) -> int | None:
    text = BeautifulSoup(html, "lxml").get_text(" ")
    match = _TOTAL_RE.search(text)
    return int(match.group(1)) if match else None


class MfiprPortalConnector:
    """POST FiltersSurface/GetNabory page by page and land each HTML partial unchanged.

    Out-of-range pages silently return page 1, so pagination stops on a repeated page.
    """

    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
        params = ctx.contract.params
        page_url = ctx.contract.urls["page"]
        ajax_url = ctx.contract.urls["ajax"]

        # Session cookie + anti-forgery token are required by the surface controller.
        page = ctx.http.get(page_url)
        soup = BeautifulSoup(page.text, "lxml")
        token_input = soup.select_one('form input[name="__RequestVerificationToken"]')
        if token_input is None:
            raise RuntimeError(f"__RequestVerificationToken not found on {page_url}")
        id_match = _PAGE_ID_RE.search(page.text)
        page_id = id_match.group(1) if id_match else str(params["page_id"])

        filters = "/".join(params.get("filters", []))
        max_pages = int(params.get("max_pages", 100))
        seen: set[tuple[str, ...]] = set()
        last_page: int | None = None

        for page_no in range(1, max_pages + 1):
            if last_page is not None and page_no > last_page:
                break
            hash_url = filters if page_no == 1 else f"{filters}/strona={page_no}".lstrip("/")
            resp = ctx.http.post(
                ajax_url,
                data={
                    "id": page_id,
                    "hashUrl": hash_url,
                    "typeOfDate": params.get("type_of_date", ""),
                    "partialName": params.get("partial_name", "MIRNaboryWnioskow2Items"),
                    "ctResultPagesAlias": params.get("ct_result_pages_alias", "MIRNaboryWnioskow"),
                    "lang": params.get("lang", "pl"),
                    "__RequestVerificationToken": token_input.get("value", ""),
                    "reCaptchaToken": "",
                },
                headers={"X-Requested-With": "XMLHttpRequest", "Referer": str(page.url)},
            )
            signature = page_signature(resp.text)
            if not signature or signature in seen:
                break
            seen.add(signature)
            if page_no == 1:
                total = total_results(resp.text)
                if total is not None:
                    last_page = max(1, math.ceil(total / len(signature)))

            yield RawArtifact(
                body=resp.content,
                filename=f"getnabory_page-{page_no:03d}.html",
                format="html",
                content_type=content_type_from_headers(resp.headers, "html"),
                source_url=ajax_url,
                meta={"hash_url": hash_url, "page": str(page_no)},
            )
