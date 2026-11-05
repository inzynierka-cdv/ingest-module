import httpx
import respx

from app.http_client import FetchError, HttpFetcher


@respx.mock
def test_retries_then_succeeds():
    route = respx.get("https://example.test/file").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, content=b"ok")]
    )
    with httpx.Client() as client:
        fetcher = HttpFetcher(client, max_retries=2, backoff_base_s=0, delay_s=0)
        resp = fetcher.get("https://example.test/file")
    assert resp.content == b"ok"
    assert route.call_count == 2


@respx.mock
def test_gives_up_after_retries():
    respx.get("https://example.test/file").mock(return_value=httpx.Response(403, text="no"))
    with httpx.Client() as client:
        fetcher = HttpFetcher(client, max_retries=1, backoff_base_s=0, delay_s=0)
        try:
            fetcher.get("https://example.test/file")
        except FetchError as exc:
            assert "403" in str(exc)
        else:
            raise AssertionError("expected FetchError")
