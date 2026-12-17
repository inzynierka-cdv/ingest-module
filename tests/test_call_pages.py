import json

import httpx
import pytest
import respx

from app.config import get_settings
from app.connectors.call_pages import CallPagesConnector, page_filename, read_targets
from app.contracts import load_contracts
from tests.test_connectors import _ctx

PAGE = "<html><body><main><h1>Nabór</h1><p>Opis</p></main></body></html>"


@pytest.fixture
def targets(tmp_path, monkeypatch):
    """Write a target list and point CALL_PAGE_TARGETS at it."""

    def _write(urls: list[str]) -> None:
        path = tmp_path / "targets.json"
        path.write_text(json.dumps({"urls": urls}), encoding="utf-8")
        monkeypatch.setenv("CALL_PAGE_TARGETS", str(path))
        get_settings.cache_clear()

    yield _write
    get_settings.cache_clear()


def contract(settings, **params):
    base = load_contracts(settings.contracts_dir)["call_page"]
    return base.model_copy(update={"params": {**base.params, **params}})


def fetch(settings, cursor=None, **params):
    # robots.txt has its own tests; elsewhere it would be one more route in every test
    params.setdefault("robots", False)
    with httpx.Client() as client:
        ctx = _ctx(contract(settings, **params), client)
        ctx.cursor = cursor or {}
        return list(CallPagesConnector().fetch(ctx)), ctx


@respx.mock
def test_each_target_lands_as_html_under_the_listed_url(settings, targets):
    targets(["https://www.funduszeunijne.gov.pl/nabory/229-start", "https://ec.europa.eu/info/x", "ftp://bad"])
    respx.get("https://www.funduszeunijne.gov.pl/nabory/229-start").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html; charset=utf-8", "etag": "v1"})
    )

    artifacts, ctx = fetch(settings)

    # ec.europa.eu is skipped by the contract, ftp:// is not a page
    assert [(a.source_url, a.filename, a.format, a.dataset) for a in artifacts] == [
        ("https://www.funduszeunijne.gov.pl/nabory/229-start", "229-start.html", "html", "www.funduszeunijne.gov.pl")
    ]
    assert ctx.new_cursor["http"]["https://www.funduszeunijne.gov.pl/nabory/229-start"] == {"etag": "v1"}


@respx.mock
def test_unchanged_pages_are_not_landed_again(settings, targets):
    url = "https://www.gov.pl/web/nfosigw/nabor-a"
    targets([url])
    route = respx.get(url).mock(return_value=httpx.Response(304))

    artifacts, ctx = fetch(settings, cursor={"http": {url: {"etag": "v1"}}})

    assert artifacts == []
    assert ctx.not_modified == [url]
    assert route.calls[0].request.headers["If-None-Match"] == "v1"


@respx.mock
def test_documents_and_failures_are_recorded_not_landed(settings, targets):
    targets(["https://example.test/regulamin.pdf", "https://example.test/gone"])
    respx.get("https://example.test/regulamin.pdf").mock(
        return_value=httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"})
    )
    respx.get("https://example.test/gone").mock(return_value=httpx.Response(404))

    artifacts, ctx = fetch(settings)

    assert artifacts == []
    assert [f.url for f in ctx.fetch_errors] == ["https://example.test/regulamin.pdf", "https://example.test/gone"]
    assert "https://example.test/regulamin.pdf" not in ctx.new_cursor.get("http", {})


@respx.mock
def test_plain_http_links_are_fetched_over_https_and_land_under_the_listed_url(settings, targets):
    url = "http://www.gov.pl/web/nfosigw/nabor-a"
    targets([url])
    plain = respx.get(url).mock(side_effect=httpx.ConnectError("reset by peer"))
    respx.get("https://www.gov.pl/web/nfosigw/nabor-a").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html", "etag": "v1"})
    )

    artifacts, ctx = fetch(settings)

    assert [a.source_url for a in artifacts] == [url]
    assert not plain.called
    assert ctx.new_cursor["http"]["https://www.gov.pl/web/nfosigw/nabor-a"] == {"etag": "v1"}


@respx.mock
def test_plain_http_falls_back_when_https_fails(settings, targets):
    url = "http://old.example.test/nabor"
    targets([url])
    respx.get("https://old.example.test/nabor").mock(side_effect=httpx.ConnectError("no TLS here"))
    respx.get(url).mock(return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html"}))

    artifacts, ctx = fetch(settings)

    assert [a.source_url for a in artifacts] == [url]
    assert ctx.fetch_errors == []


def test_no_list_yet_is_not_an_error(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("CALL_PAGE_TARGETS", str(tmp_path / "missing.json"))
    get_settings.cache_clear()
    try:
        artifacts, ctx = fetch(settings)
    finally:
        get_settings.cache_clear()
    assert artifacts == [] and ctx.fetch_errors == []


@respx.mock
def test_max_pages_caps_the_run(settings, targets):
    targets([f"https://example.test/n{i}" for i in range(5)])
    respx.get(url__startswith="https://example.test/").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html"})
    )
    artifacts, _ = fetch(settings, max_pages=2)
    assert len(artifacts) == 2


def test_read_targets_keeps_only_http_urls(tmp_path):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"urls": ["https://a.test/x", "mailto:x@y", 5, "http://b.test"]}))
    assert read_targets(str(path)) == ["https://a.test/x", "http://b.test"]


def test_page_filename():
    assert page_filename("https://a.test/nabory/229-start/") == "229-start.html"
    assert page_filename("https://a.test/strona.html") == "strona.html"
    assert page_filename("https://a.test") == "download.html"


def test_absent_targets_preserve_validators_and_offset(settings, tmp_path, monkeypatch, targets):
    cursor = {"http": {"https://a.test/p": {"etag": "1"}}, "offset": 1}
    monkeypatch.setenv("CALL_PAGE_TARGETS", str(tmp_path / "missing.json"))
    get_settings.cache_clear()
    assert fetch(settings, cursor)[1].new_cursor == cursor
    targets([])
    assert fetch(settings, cursor)[1].new_cursor == {}


@pytest.mark.parametrize("data", [{}, {"urls": "bad"}, {"urls": ["ftp://invalid"]}])
def test_bad_publication_is_not_an_empty_list(tmp_path, data):
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_targets(str(path))


@respx.mock
def test_next_run_reaches_deferred_pages_and_preserves_etags(settings, targets):
    urls = [f"https://a.test/{i}" for i in range(3)]
    targets(urls)
    respx.get(url__startswith="https://a.test/").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html", "etag": "v1"})
    )
    _, first = fetch(settings, max_pages=2)
    artifacts, second = fetch(settings, first.new_cursor, max_pages=2)
    assert [a.source_url for a in artifacts] == [urls[2], urls[0]]
    assert set(second.new_cursor["http"]) == set(urls)
