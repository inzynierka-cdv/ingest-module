import logging
import time
from typing import Any

import httpx

from app.config import Settings

log = logging.getLogger(__name__)

RETRY_STATUSES = {403, 408, 425, 429, 500, 502, 503, 504}


def retry_delay(attempt: int, retry_after: str | None, base_s: float) -> float:
    """Exponential backoff, raised to a numeric Retry-After when the server asks for longer."""
    delay = base_s * (2 ** attempt)
    if retry_after and retry_after.isdigit():
        delay = max(delay, float(retry_after))
    return delay


class FetchError(Exception):
    pass


class HttpFetcher:
    """httpx wrapper with polite pacing, retries with exponential backoff and conditional GETs."""

    def __init__(self, client: httpx.Client, max_retries: int = 3, backoff_base_s: float = 2.0,
                 delay_s: float = 0.0):
        self.client = client
        self.max_retries = max_retries
        self.backoff_base_s = backoff_base_s
        self.delay_s = delay_s
        self._last_request_at: float | None = None

    @classmethod
    def from_settings(cls, settings: Settings, delay_s: float = 0.0) -> "HttpFetcher":
        client = httpx.Client(
            timeout=settings.http_timeout_s,
            follow_redirects=True,
            headers={"User-Agent": settings.http_user_agent, "Accept-Language": "pl,en;q=0.8"},
        )
        return cls(client, settings.http_max_retries, settings.http_backoff_base_s, delay_s)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "HttpFetcher":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _pace(self) -> None:
        if self.delay_s and self._last_request_at is not None:
            wait = self.delay_s - (time.monotonic() - self._last_request_at)
            if wait > 0:
                time.sleep(wait)
        self._last_request_at = time.monotonic()

    def request(self, method: str, url: str, *, ok_statuses: tuple[int, ...] = (), **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            self._pace()
            try:
                resp = self.client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise FetchError(f"{method} {url}: {exc}") from exc
                self._sleep_backoff(attempt, None)
                attempt += 1
                continue
            if resp.is_success or resp.status_code in ok_statuses:
                return resp
            if resp.status_code in RETRY_STATUSES and attempt < self.max_retries:
                log.warning("%s %s -> %s, retry %d", method, url, resp.status_code, attempt + 1)
                retry_after = resp.headers.get("Retry-After")
                resp.close()
                self._sleep_backoff(attempt, retry_after)
                attempt += 1
                continue
            raise FetchError(f"{method} {url} -> HTTP {resp.status_code}")

    def _sleep_backoff(self, attempt: int, retry_after: str | None) -> None:
        delay = retry_delay(attempt, retry_after, self.backoff_base_s)
        if delay > 0:
            time.sleep(delay)

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def get_conditional(self, url: str, cursor: dict[str, Any], new_cursor: dict[str, Any]) -> httpx.Response | None:
        """GET with If-None-Match/If-Modified-Since from cursor['http'][url].

        Returns None on 304. Records validators for url in new_cursor either way.
        """
        previous = cursor.get("http", {}).get(url, {})
        headers = {}
        if previous.get("etag"):
            headers["If-None-Match"] = previous["etag"]
        if previous.get("last_modified"):
            headers["If-Modified-Since"] = previous["last_modified"]
        resp = self.get(url, headers=headers, ok_statuses=(304,))
        validators = new_cursor.setdefault("http", {})
        if resp.status_code == 304:
            validators[url] = previous
            return None
        validators[url] = {
            k: v for k, v in (("etag", resp.headers.get("etag")),
                              ("last_modified", resp.headers.get("last-modified"))) if v
        }
        return resp
