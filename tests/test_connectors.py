from urllib.parse import parse_qs

import httpx
import respx

from app.connectors.feng import FengConnector, current_document_url
from app.connectors.mfipr_portal import MfiprPortalConnector
from app.connectors.mfipr_xlsx import MfiprXlsxConnector, discover_xlsx_links
from app.connectors.base import FetchContext
from app.contracts import load_contracts
from app.http_client import HttpFetcher
from tests.conftest import XLSX_BYTES, fixture_text


def _ctx(contract, client: httpx.Client) -> FetchContext:
    return FetchContext(
        contract=contract,
        http=HttpFetcher(client, max_retries=0, backoff_base_s=0, delay_s=0),
        since=None,
        cursor={},
    )


def test_discover_xlsx_links_dedupes():
    html = fixture_text("xlsx_index.html")
    links = discover_xlsx_links(html, "https://www.funduszeunijne.gov.pl/aktualne-nabory")
    assert links == [
        "https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx",
        "https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx",
    ]


def test_feng_prefers_button_over_older_span():
    url = current_document_url(
        fixture_text("feng_page.html"),
        "https://nowoczesnagospodarka.gov.pl/dokumenty/harmonogram/",
    )
    assert url.endswith("XX_aktualizacja_harmonogramu_naborow_FENG.xlsx")


@respx.mock
def test_mfipr_xlsx_lands_index_and_each_workbook(settings):
    index = "https://www.funduszeunijne.gov.pl/aktualne-nabory"
    respx.get(index).mock(return_value=httpx.Response(200, text=fixture_text("xlsx_index.html")))
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES, headers={"ETag": '"k1"'})
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg", headers={"ETag": '"r1"'})
    )
    gone = respx.get("https://www.funduszeunijne.gov.pl/media/missing.xlsx")
    # not in the fixture; just ensuring we don't request extras
    contract = load_contracts(settings.contracts_dir)["xlsx"]
    with httpx.Client() as client:
        artifacts = list(MfiprXlsxConnector().fetch(_ctx(contract, client)))
    assert [a.filename for a in artifacts] == [
        "aktualne-nabory.html",
        "NABORY_Krajowe.xlsx",
        "NABORY_Regionalne.xlsx",
    ]
    assert all(a.format in {"html", "xlsx"} for a in artifacts)
    assert [a.meta.get("page_url") for a in artifacts if a.format == "xlsx"] == [index, index]
    assert gone.call_count == 0


@respx.mock
def test_mfipr_xlsx_skips_not_modified_and_records_404(settings):
    index = "https://www.funduszeunijne.gov.pl/aktualne-nabory"
    respx.get(index).mock(return_value=httpx.Response(200, text=fixture_text("xlsx_index.html")))
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(304)
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(404, text="gone")
    )
    contract = load_contracts(settings.contracts_dir)["xlsx"]
    cursor = {
        "http": {
            "https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx": {"etag": '"k1"'},
        }
    }
    with httpx.Client() as client:
        ctx = _ctx(contract, client)
        ctx.cursor = cursor
        artifacts = list(MfiprXlsxConnector().fetch(ctx))
    assert [a.filename for a in artifacts] == ["aktualne-nabory.html"]
    assert ctx.not_modified == ["https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx"]
    assert len(ctx.fetch_errors) == 1
    assert "404" in ctx.fetch_errors[0].error


@respx.mock
def test_mfipr_portal_paginates_until_last_page(settings):
    page_url = "https://www.funduszeunijne.gov.pl/strony/skorzystaj/nabory/"
    ajax_url = "https://www.funduszeunijne.gov.pl/umbraco/surface/FiltersSurface/GetNabory"
    respx.get(page_url).mock(return_value=httpx.Response(200, text=fixture_text("portal_page.html")))

    def ajax(request: httpx.Request) -> httpx.Response:
        fields = parse_qs(request.content.decode())
        assert fields["__RequestVerificationToken"] == ["test-token"]
        assert "3756=657" in fields["hashUrl"][0]
        page = fields["hashUrl"][0]
        html = fixture_text("portal_results_p2.html" if "strona=2" in page else "portal_results_p1.html")
        return httpx.Response(200, text=html)

    respx.post(ajax_url).mock(side_effect=ajax)
    contract = load_contracts(settings.contracts_dir)["portal"]
    with httpx.Client() as client:
        artifacts = list(MfiprPortalConnector().fetch(_ctx(contract, client)))
    assert [a.filename for a in artifacts] == ["getnabory_page-001.html", "getnabory_page-002.html"]
    assert artifacts[0].meta["page"] == "1"
    assert artifacts[1].meta["page"] == "2"


@respx.mock
def test_feng_downloads_current_xlsx_per_dataset(settings):
    page = "https://nowoczesnagospodarka.gov.pl/dokumenty/harmonogram-naborow-w-programie-fundusze-europejskie-dla-nowoczesnej-gospodarki/"
    paih = "https://funduszeeuropejskie.gov.pl/dokumenty/harmonogram-naborow-grantowych-fengpaih/"
    current = "https://nowoczesnagospodarka.gov.pl/wp-content/uploads/2026/07/XX_aktualizacja_harmonogramu_naborow_FENG.xlsx"
    paih_xlsx = "https://funduszeeuropejskie.gov.pl/wp-content/uploads/2026/07/XX_aktualizacja_harmonogramu_naborow_FENG.xlsx"
    respx.get(page).mock(return_value=httpx.Response(200, text=fixture_text("feng_page.html")))
    respx.get(paih).mock(return_value=httpx.Response(200, text=fixture_text("feng_page.html")))
    respx.get(current).mock(return_value=httpx.Response(200, content=XLSX_BYTES, headers={"ETag": '"f1"'}))
    respx.get(paih_xlsx).mock(return_value=httpx.Response(200, content=XLSX_BYTES + b"p"))
    contract = load_contracts(settings.contracts_dir)["feng"]
    with httpx.Client() as client:
        artifacts = list(FengConnector().fetch(_ctx(contract, client)))
    assert [a.dataset for a in artifacts] == ["feng_harmonogram", "feng_paih"]
    assert all(a.format == "xlsx" for a in artifacts)
    assert [a.meta["page_url"] for a in artifacts] == [page, paih]
