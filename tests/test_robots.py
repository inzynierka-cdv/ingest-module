import json

import httpx
import pytest
import respx

from app.config import get_settings
from app.connectors.call_documents import CallDocumentsConnector
from app.connectors.call_pages import CallPagesConnector
from app.contracts import load_contracts
from app.http_client import HttpFetcher
from app.robots import RobotsPolicy
from tests.test_connectors import _ctx

PAGE = "<html><body><main><h1>Nabór</h1></main></body></html>"
HTML = {"content-type": "text/html; charset=utf-8"}
UA = "ingest-module/0.1 (+granty-msp)"
# As fers.mrpips.gov.pl served it on 2026-12-16 (shortened)
FERS_ROBOTS = "User-agent: *\nCrawl-delay: 5\nDisallow: /*?sq_content_src=\nDisallow: /_designs\n"


class FakeTime:
    """A clock that only moves when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


@pytest.fixture
def fake_time(monkeypatch):
    fake = FakeTime()
    monkeypatch.setattr("app.robots.time", fake)
    return fake


def policy(client: httpx.Client, max_crawl_delay_s: float = 30) -> RobotsPolicy:
    return RobotsPolicy(HttpFetcher(client, max_retries=0, backoff_base_s=0), UA, max_crawl_delay_s=max_crawl_delay_s)


@respx.mock
def test_crawl_delay_spaces_requests_to_that_host_only(fake_time):
    respx.get("https://fers.mrpips.gov.pl/robots.txt").mock(return_value=httpx.Response(200, text=FERS_ROBOTS))
    respx.get("https://www.gov.pl/robots.txt").mock(return_value=httpx.Response(200, text="User-Agent: *\nAllow: /\n"))
    with httpx.Client() as client:
        robots = policy(client)
        for url in ("https://fers.mrpips.gov.pl/a", "https://www.gov.pl/web/x", "https://fers.mrpips.gov.pl/b",
                    "https://www.gov.pl/web/y"):
            assert robots.refusal(url) is None
            robots.wait(url)
            fake_time.now += 1  # the request itself
    # fers: robots.txt, then /a waits out 5 s; /b came 2 s after /a, so 3 s more. gov.pl asks for nothing
    assert fake_time.sleeps == [5, 3]


@respx.mock
def test_disallowed_paths_are_refused_and_the_rest_allowed(fake_time):
    route = respx.get("https://fers.mrpips.gov.pl/robots.txt").mock(return_value=httpx.Response(200, text=FERS_ROBOTS))
    with httpx.Client() as client:
        robots = policy(client)
        assert robots.refusal("https://fers.mrpips.gov.pl/_designs/x") == "disallowed by robots.txt"
        assert robots.refusal("https://fers.mrpips.gov.pl/media/123/Regulamin.pdf") is None
    # Read once per host and run
    assert route.call_count == 1


@respx.mock
@pytest.mark.parametrize("status", [404, 403, 401])
def test_missing_or_refused_robots_allows_everything(fake_time, status):
    route = respx.get("https://a.test/robots.txt").mock(return_value=httpx.Response(status))
    with httpx.Client() as client:
        assert policy(client).refusal("https://a.test/nabor") is None
    # A refusal is not retried
    assert route.call_count == 1


@respx.mock
def test_unreachable_robots_skips_the_host(fake_time):
    respx.get("https://a.test/robots.txt").mock(return_value=httpx.Response(503))
    with httpx.Client() as client:
        assert "unreachable" in policy(client).refusal("https://a.test/nabor")


@respx.mock
def test_plain_http_host_without_tls_reads_robots_over_http(fake_time):
    respx.get("https://old.test/robots.txt").mock(side_effect=httpx.ConnectError("no TLS"))
    respx.get("http://old.test/robots.txt").mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /x\n"))
    with httpx.Client() as client:
        robots = policy(client)
        assert robots.refusal("http://old.test/nabor") is None
        assert robots.refusal("http://old.test/x/1") == "disallowed by robots.txt"


@respx.mock
def test_rules_for_our_agent_win_over_the_wildcard(fake_time):
    text = "User-agent: *\nDisallow:\n\nUser-agent: ingest-module\nDisallow: /\n"
    respx.get("https://a.test/robots.txt").mock(return_value=httpx.Response(200, text=text))
    with httpx.Client() as client:
        assert policy(client).refusal("https://a.test/nabor") == "disallowed by robots.txt"


@respx.mock
def test_a_delay_above_the_maximum_skips_the_host(fake_time):
    respx.get("https://slow.test/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 120\n")
    )
    with httpx.Client() as client:
        assert "120 s" in policy(client, max_crawl_delay_s=30).refusal("https://slow.test/nabor")


@respx.mock
def test_request_rate_counts_as_a_delay(fake_time):
    respx.get("https://a.test/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nRequest-rate: 1/10\n")
    )
    with httpx.Client() as client:
        robots = policy(client)
        robots.refusal("https://a.test/n")
        robots.wait("https://a.test/n")
    assert fake_time.sleeps == [10]


# --- through the connectors ---


@pytest.fixture
def target_file(tmp_path, monkeypatch):
    def _write(env: str, urls: list[str]) -> None:
        path = tmp_path / f"{env}.json"
        path.write_text(json.dumps({"urls": urls}), encoding="utf-8")
        monkeypatch.setenv(env, str(path))
        get_settings.cache_clear()

    yield _write
    get_settings.cache_clear()


def run(settings, source: str, connector):
    contract = load_contracts(settings.contracts_dir)[source]
    assert contract.params["robots"] is True
    with httpx.Client() as client:
        ctx = _ctx(contract, client)
        return list(connector.fetch(ctx)), ctx


@respx.mock
def test_call_pages_keep_fers_crawl_delay_and_skip_disallowed_paths(settings, target_file, fake_time):
    pages = ["https://fers.mrpips.gov.pl/nabory/1", "https://fers.mrpips.gov.pl/nabory/2",
             "https://fers.mrpips.gov.pl/_designs/3"]
    target_file("CALL_PAGE_TARGETS", pages)
    respx.get("https://fers.mrpips.gov.pl/robots.txt").mock(return_value=httpx.Response(200, text=FERS_ROBOTS))
    disallowed = respx.get(pages[2]).mock(return_value=httpx.Response(200, text=PAGE, headers=HTML))
    for url in pages[:2]:
        respx.get(url).mock(return_value=httpx.Response(200, text=PAGE, headers=HTML))

    artifacts, ctx = run(settings, "call_page", CallPagesConnector())

    assert [a.source_url for a in artifacts] == pages[:2]
    assert [(f.url, f.error) for f in ctx.fetch_errors] == [(pages[2], "disallowed by robots.txt")]
    assert not disallowed.called
    # Nothing else moves the fake clock: each request waits the full 5 s after the one before it
    assert fake_time.sleeps == [5, 5]


@respx.mock
def test_call_documents_refused_by_robots_stay_due(settings, target_file, fake_time):
    url = "https://a.test/private/regulamin.pdf"
    target_file("CALL_DOCUMENT_TARGETS", [url])
    respx.get("https://a.test/robots.txt").mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private\n"))

    artifacts, ctx = run(settings, "call_document", CallDocumentsConnector())

    assert artifacts == []
    assert [f.error for f in ctx.fetch_errors] == ["disallowed by robots.txt"]
    # Not recorded as fetched: asked again next run
    assert url not in ctx.new_cursor.get("fetched", {})
