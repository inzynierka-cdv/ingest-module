from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.connectors.feng import FengConnector, current_document_url
from app.connectors.mfipr_portal import MfiprPortalConnector, facet_label, facet_values, filter_prefix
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
    links = discover_xlsx_links(html, "https://funduszeeuropejskie.gov.pl/aktualne-nabory/")
    assert links == [
        "https://funduszeeuropejskie.gov.pl/media/1/NABORY_Krajowe.xlsx",
        "https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx",
    ]


def test_feng_prefers_button_over_older_span():
    url = current_document_url(
        fixture_text("feng_page.html"),
        "https://nowoczesnagospodarka.gov.pl/dokumenty/harmonogram/",
    )
    assert url.endswith("XX_aktualizacja_harmonogramu_naborow_FENG.xlsx")


@respx.mock
def test_mfipr_xlsx_lands_only_workbooks(settings, caplog):
    index = "https://funduszeeuropejskie.gov.pl/aktualne-nabory/"
    respx.get(index).mock(return_value=httpx.Response(200, text=fixture_text("xlsx_index.html")))
    respx.get("https://funduszeeuropejskie.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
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
        # The HTML index is not part of the loader contract.
        "NABORY_Krajowe.xlsx",
        "NABORY_Regionalne.xlsx",
    ]
    assert "expected at least 3 workbooks, found 2" in caplog.text
    assert all(a.format == "xlsx" for a in artifacts)
    assert [a.meta.get("page_url") for a in artifacts if a.format == "xlsx"] == [index, index]
    assert gone.call_count == 0


@respx.mock
def test_mfipr_xlsx_skips_not_modified_and_records_404(settings):
    index = "https://funduszeeuropejskie.gov.pl/aktualne-nabory/"
    respx.get(index).mock(return_value=httpx.Response(200, text=fixture_text("xlsx_index.html")))
    respx.get("https://funduszeeuropejskie.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(304)
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(404, text="gone")
    )
    contract = load_contracts(settings.contracts_dir)["xlsx"]
    cursor = {
        "http": {
            "https://funduszeeuropejskie.gov.pl/media/1/NABORY_Krajowe.xlsx": {"etag": '"k1"'},
        }
    }
    with httpx.Client() as client:
        ctx = _ctx(contract, client)
        ctx.cursor = cursor
        artifacts = list(MfiprXlsxConnector().fetch(ctx))
    assert artifacts == []
    assert ctx.not_modified == ["https://funduszeeuropejskie.gov.pl/media/1/NABORY_Krajowe.xlsx"]
    assert len(ctx.fetch_errors) == 1
    assert "404" in ctx.fetch_errors[0].error


PORTAL_PAGE = "https://www.funduszeunijne.gov.pl/strony/skorzystaj/nabory/"
PORTAL_AJAX = "https://www.funduszeunijne.gov.pl/umbraco/surface/FiltersSurface/GetNabory"


def _portal_contract(settings, **params):
    contract = load_contracts(settings.contracts_dir)["portal"]
    return contract.model_copy(update={"params": {**contract.params, **params}})


def _results(total: int, label: str, slugs: list[str]) -> str:
    """A GetNabory partial as the portal returns it: the headline with the active filters, then the calls."""
    items = "".join(f'<li class="row"><a href="/nabory/{slug}/" class="title">{slug}</a></li>' for slug in slugs)
    return (
        f'<h2 class="filter-headline">Dostępne <b>{total} ogłoszeń naborów wniosków</b> z: '
        f'<span id="hideItem"><b>{label}</b></span>'
        f'<a href="#" class="filter-close" onclick=\'closeFilterItem(event,"MIRFiszkaFiltryTypBeneficjenta","{label}")\'>'
        f"&times;</a></h2>"
        f'<ul id="applications-list">{items}</ul>'
    )


@respx.mock
def test_mfipr_portal_paginates_until_last_page(settings):
    respx.get(PORTAL_PAGE).mock(return_value=httpx.Response(200, text=fixture_text("portal_page.html")))

    def ajax(request: httpx.Request) -> httpx.Response:
        fields = parse_qs(request.content.decode())
        assert fields["__RequestVerificationToken"] == ["test-token"]
        assert "3756=657" in fields["hashUrl"][0]
        page = fields["hashUrl"][0]
        html = fixture_text("portal_results_p2.html" if "strona=2" in page else "portal_results_p1.html")
        return httpx.Response(200, text=html)

    respx.post(PORTAL_AJAX).mock(side_effect=ajax)
    # Without facets the contract's filters are one search, landed page by page
    contract = _portal_contract(settings, facets=[], filters=["3756=657", "3762=1197", "3762=1198"])
    with httpx.Client() as client:
        artifacts = list(MfiprPortalConnector().fetch(_ctx(contract, client)))
    assert [a.filename for a in artifacts] == ["getnabory_page-001.html", "getnabory_page-002.html"]
    assert artifacts[0].meta["page"] == "1"
    assert artifacts[1].meta["page"] == "2"
    assert artifacts[1].meta["hash_url"] == "3756=657/3762=1197/3762=1198/strona=2"


def test_facet_values_come_from_the_search_page_dictionary():
    page = fixture_text("portal_page_facets.html")
    prefix = filter_prefix(page, "3756")
    assert prefix == "MIRFiszkaFiltryTypBeneficjenta"
    # Ordered by id; the programme key that ends in 3756 belongs to another group
    assert facet_values(page, prefix) == ["657", "662", "697"]
    with pytest.raises(RuntimeError, match="9999"):
        filter_prefix(page, "9999")


def test_facet_label_is_read_from_the_results_headline():
    html = _results(2, "Organizacje zrzeszające pracodawc&#243;w", ["a"])
    assert facet_label(html, "MIRFiszkaFiltryTypBeneficjenta") == "Organizacje zrzeszające pracodawców"
    assert facet_label(html, "MIRFiszkaFiltryStannaboru") is None


@respx.mock
def test_mfipr_portal_lands_one_complete_file_per_facet_value(settings):
    respx.get(PORTAL_PAGE).mock(return_value=httpx.Response(200, text=fixture_text("portal_page_facets.html")))
    pages = {
        "3756=657/3762=1197/3762=1198": _results(3, "Mikro, małe i średnie przedsiębiorstwa", ["a", "b"]),
        "3756=657/3762=1197/3762=1198/strona=2": _results(3, "Mikro, małe i średnie przedsiębiorstwa", ["c"]),
        "3756=662/3762=1197/3762=1198": _results(0, "Jednostki Samorządu Terytorialnego", []),
        "3756=697/3762=1197/3762=1198": _results(1, "Duże przedsiębiorstwa", ["b"]),
    }
    asked: list[str] = []

    def ajax(request: httpx.Request) -> httpx.Response:
        hash_url = parse_qs(request.content.decode())["hashUrl"][0]
        asked.append(hash_url)
        return httpx.Response(200, text=pages[hash_url])

    respx.post(PORTAL_AJAX).mock(side_effect=ajax)
    with httpx.Client() as client:
        artifacts = list(MfiprPortalConnector().fetch(_ctx(_portal_contract(settings), client)))

    # A value without calls lands nothing; the others land all their pages in one file
    assert [a.filename for a in artifacts] == ["getnabory_3756-657.html", "getnabory_3756-697.html"]
    sme = artifacts[0]
    assert sme.meta == {
        "hash_url": "3756=657/3762=1197/3762=1198",
        "facet": "beneficiary",
        "facet_value": "657",
        "facet_label": "Mikro, małe i średnie przedsiębiorstwa",
        "pages": "2",
        "results": "3",
    }
    assert sme.body.decode("utf-8").count('<ul id="applications-list">') == 2
    assert [slug for slug in ("/nabory/a/", "/nabory/b/", "/nabory/c/") if slug in sme.body.decode("utf-8")] == [
        "/nabory/a/", "/nabory/b/", "/nabory/c/"
    ]
    assert sme.content_type == "text/html; charset=utf-8"
    assert "3756=662/3762=1197/3762=1198/strona=2" not in asked


@respx.mock
def test_mfipr_portal_lands_nothing_of_a_facet_when_one_value_is_incomplete(settings):
    respx.get(PORTAL_PAGE).mock(return_value=httpx.Response(200, text=fixture_text("portal_page_facets.html")))
    pages = {
        "3756=657/3762=1197/3762=1198": _results(1, "Mikro, małe i średnie przedsiębiorstwa", ["a"]),
        "3756=662/3762=1197/3762=1198": _results(1, "Jednostki Samorządu Terytorialnego", ["b"]),
        # The headline counts 12 calls, but the second page repeats the first: two of them never come back
        "3756=697/3762=1197/3762=1198": _results(12, "Duże przedsiębiorstwa", [str(n) for n in range(10)]),
        "3756=697/3762=1197/3762=1198/strona=2": _results(12, "Duże przedsiębiorstwa", [str(n) for n in range(10)]),
    }
    respx.post(PORTAL_AJAX).mock(
        side_effect=lambda request: httpx.Response(200, text=pages[parse_qs(request.content.decode())["hashUrl"][0]])
    )
    landed = []
    with httpx.Client() as client, pytest.raises(RuntimeError, match=r"697 \(10 of 12\)"):
        for artifact in MfiprPortalConnector().fetch(_ctx(_portal_contract(settings), client)):
            landed.append(artifact)
    assert landed == []


@respx.mock
def test_mfipr_portal_skips_listed_facet_values(settings):
    respx.get(PORTAL_PAGE).mock(return_value=httpx.Response(200, text=fixture_text("portal_page_facets.html")))
    route = respx.post(PORTAL_AJAX).mock(
        return_value=httpx.Response(200, text=_results(1, "Jednostki Samorządu Terytorialnego", ["b"]))
    )
    contract = _portal_contract(settings, facets=[{"group": "3756", "name": "beneficiary", "skip_values": ["657", 697]}])
    with httpx.Client() as client:
        artifacts = list(MfiprPortalConnector().fetch(_ctx(contract, client)))
    assert [a.meta["facet_value"] for a in artifacts] == ["662"]
    assert route.call_count == 1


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


def test_mfipr_warns_about_another_spreadsheet_format(caplog):
    html = '<a href="dane.ods">ODS</a><a href="nabory.XLSX?v=2">Nabory</a>'
    assert discover_xlsx_links(html, "https://a.test/") == ["https://a.test/nabory.XLSX?v=2"]
    assert "dane.ods" in caplog.text
