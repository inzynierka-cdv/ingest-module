from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.sinks.base import SinkError

# Stand-in host from .env.example. A PUT against it is never a real bucket.
PLACEHOLDER_HOST = "landing.placeholder.invalid"


@dataclass(frozen=True)
class LandingRequest:
    """Everything a landing PUT needs. Building this does not touch the network."""

    method: str
    url: str
    headers: dict[str, str]
    body: bytes


def build_landing_request(
    base_url: str,
    path: str,
    body: bytes,
    content_type: str,
    metadata: dict[str, str],
    auth_token: str | None = None,
) -> LandingRequest:
    url = f"{base_url.rstrip('/')}/{quote(path)}"
    headers = {"Content-Type": content_type}
    for key, value in metadata.items():
        # Header values must be ASCII; URLs and filenames can contain Polish characters.
        headers[f"X-Ingest-{key.replace('_', '-').title()}"] = quote(value, safe=":/?=&%@+,;~")
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    return LandingRequest(method="PUT", url=url, headers=headers, body=body)


def landing_target_ready(base_url: str, dispatch: bool) -> bool:
    """True only when dispatch is on and the base URL is not the placeholder."""
    if not dispatch:
        return False
    host = base_url.split("://", 1)[-1].split("/", 1)[0].split("@")[-1].split(":")[0]
    return bool(host) and host != PLACEHOLDER_HOST


def send_landing_request(client: httpx.Client, request: LandingRequest) -> str:
    """The only place a landing PUT is executed."""
    try:
        resp = client.put(request.url, content=request.body, headers=request.headers)
    except httpx.HTTPError as exc:
        raise SinkError(f"PUT {request.url} failed: {exc}") from exc
    try:
        if resp.status_code >= 300:
            raise SinkError(f"PUT {request.url} returned {resp.status_code}: {resp.text[:300]}")
        return request.url
    finally:
        resp.close()
