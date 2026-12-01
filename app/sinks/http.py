import httpx

from app.sinks.landing import build_landing_request, send_landing_request


class HttpSink:
    """PUTs raw objects to the landing service: PUT {base_url}/{path} with X-Ingest-* headers."""

    def __init__(self, base_url: str, auth_token: str | None = None, timeout_s: float = 120.0,
                 client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.auth_token = auth_token
        self.timeout_s = timeout_s
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_s)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        request = build_landing_request(
            self.base_url, path, body, content_type, metadata, self.auth_token
        )
        return send_landing_request(self._client, request)
