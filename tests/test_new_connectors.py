import json
from datetime import datetime, timezone

import httpx
import respx

from app.connectors.bzp import BzpConnector
from app.connectors.govpl import GovplConnector, title_links
from app.connectors.sedia import SediaConnector
from app.connectors.ted import TedConnector
from app.contracts import load_contracts
from tests.conftest import fixture_text
from tests.test_connectors import _ctx


def test_title_links_are_absolute_and_unique():
    links = title_links(fixture_text("govpl_list.html"), "https://www.gov.pl/web/nfosigw/lista")
    assert links == [
        "https://www.gov.pl/web/nfosigw/nabor-a",
        "https://www.gov.pl/web/nfosigw/nabor-b",
    ]


@respx.mock
def test_govpl_lands_the_page_and_each_title_link(settings):
    listing = "https://www.gov.pl/web/nfosigw/lista"
    respx.get(listing).mock(return_value=httpx.Response(200, text=fixture_text("govpl_list.html")))
    respx.get("https://www.gov.pl/web/nfosigw/nabor-a").mock(return_value=httpx.Response(200, text="<p>a</p>"))
    respx.get("https://www.gov.pl/web/nfosigw/nabor-b").mock(return_value=httpx.Response(200, text="<p>b</p>"))
    contract = load_contracts(settings.contracts_dir)["govpl"]
    params = dict(contract.params)
    params["pages"] = [{"dataset": "nfosigw", "url": listing}]
    contract = contract.model_copy(update={"params": params})
    with httpx.Client() as client:
        artifacts = list(GovplConnector().fetch(_ctx(contract, client)))
    assert [a.filename for a in artifacts] == ["nfosigw.html", "nabor-a", "nabor-b"]
    assert all(a.dataset == "nfosigw" for a in artifacts)


@respx.mock
def test_sedia_sends_json_parts_and_stops_after_the_last_page(settings):
    url = "https://api.tech.ec.europa.eu/search-api/prod/rest/search"
    seen_types: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["pageNumber"])
        body = request.content.decode()
        assert "application/json" in body
        seen_types.append("8" if '"8"' in body else "1")
        total = 2
        results = [{}] if page <= total else []
        return httpx.Response(200, json={"totalResults": total, "results": results})

    respx.post(url).mock(side_effect=respond)
    contract = load_contracts(settings.contracts_dir)["sedia"]
    params = dict(contract.params)
    params["page_size"] = 1
    contract = contract.model_copy(update={"params": params})
    with httpx.Client() as client:
        artifacts = list(SediaConnector().fetch(_ctx(contract, client)))
    assert [a.filename for a in artifacts] == [
        "sedia_type1_page-001.json",
        "sedia_type1_page-002.json",
        "sedia_type8_page-001.json",
        "sedia_type8_page-002.json",
    ]
    assert seen_types == ["1", "1", "8", "8"]


@respx.mock
def test_bzp_pages_until_a_short_page(settings):
    url = "https://ezamowienia.gov.pl/mo-board/api/v1/notice"
    pages: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        pages.append(query["PageNumber"])
        assert query["NoticeType"] == "ContractNotice"
        assert query["PageSize"] == "1"
        assert query["PublicationDateFrom"] == "2026-11-12"
        payload = [{"noticeNumber": "a"}] if query["PageNumber"] == "1" else []
        return httpx.Response(200, json=payload)

    respx.get(url).mock(side_effect=respond)
    contract = load_contracts(settings.contracts_dir)["bzp"]
    params = dict(contract.params)
    params["page_size"] = 1
    contract = contract.model_copy(update={"params": params})
    with httpx.Client() as client:
        ctx = _ctx(contract, client)
        ctx.since = datetime(2026, 11, 12, tzinfo=timezone.utc)
        artifacts = list(BzpConnector().fetch(ctx))
    assert pages == ["1", "2"]
    assert artifacts[0].meta["publication_from"] == "2026-11-12"
    assert artifacts[0].dataset == "ContractNotice"
    assert json.loads(artifacts[1].body) == []


@respx.mock
def test_ted_follows_iteration_token_and_stops_on_a_short_page(settings):
    url = "https://api.ted.europa.eu/v3/notices/search"
    tokens: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        tokens.append(body.get("iterationNextToken"))
        assert body["paginationMode"] == "ITERATION"
        assert body["scope"] == "ACTIVE"
        assert "title-proc" in body["fields"]
        if body.get("iterationNextToken") is None:
            return httpx.Response(200, json={"notices": [{"publication-number": "1"}], "iterationNextToken": "next"})
        return httpx.Response(200, json={"notices": [], "iterationNextToken": "ignored"})

    respx.post(url).mock(side_effect=respond)
    contract = load_contracts(settings.contracts_dir)["ted"]
    params = dict(contract.params)
    params["limit"] = 1
    contract = contract.model_copy(update={"params": params})
    with httpx.Client() as client:
        artifacts = list(TedConnector().fetch(_ctx(contract, client)))
    assert tokens == [None, "next"]
    assert [a.filename for a in artifacts] == ["ted_page-001.json", "ted_page-002.json"]
