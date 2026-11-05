from urllib.parse import quote

import httpx

from app.sinks.base import SinkError


class HttpSink:
    """PUTs raw objects to the landing service: PUT {base_url}/{path} with X-Ingest-* headers."""

    def __init__(self, base_url: str, auth_token: str | None = None, timeout_s: float = 120.0,
                 client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.auth_token = auth_token
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_s)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        url = f"{self.base_url}/{quote(path)}"
        headers = {"Content-Type": content_type}
        for key, value in metadata.items():
            # Header values must be ASCII; URLs/filenames can contain Polish characters.
            headers[f"X-Ingest-{key.replace('_', '-').title()}"] = quote(value, safe=":/?=&%@+,;~")
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        try:
            resp = self._client.put(url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            raise SinkError(f"PUT {url} failed: {exc}") from exc
        try:
            if resp.status_code >= 300:
                raise SinkError(f"PUT {url} returned {resp.status_code}: {resp.text[:300]}")
            return url
        finally:
            resp.close()
