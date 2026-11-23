import json
import logging
from pathlib import Path

import httpx

from app.sinks.base import SinkError
from app.sinks.landing import build_landing_request, landing_target_ready, send_landing_request
from app.sinks.local import LocalSink

log = logging.getLogger(__name__)


class PreparingSink:
    """Writes the file locally and a ``*.landing.json`` describing the PUT.

    ``send_landing_request`` runs only when a real bucket URL is configured and
    ``landing_dispatch`` is on. Until then the descriptor is the whole push.
    """

    def __init__(
        self,
        local: LocalSink,
        base_url: str,
        auth_token: str | None = None,
        *,
        dispatch: bool = False,
        timeout_s: float = 120.0,
        client: httpx.Client | None = None,
    ):
        self.local = local
        self.base_url = base_url
        self.auth_token = auth_token
        self.dispatch = dispatch
        self.timeout_s = timeout_s
        self._client = client
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        local_uri = self.local.put(path, body, content_type, metadata)
        request = build_landing_request(
            self.base_url, path, body, content_type, metadata, self.auth_token
        )
        ready = landing_target_ready(self.base_url, self.dispatch)
        self._write_descriptor(path, request, dispatched=False)
        if not ready:
            log.info("landing PUT prepared, not sent: %s", request.url)
            return local_uri
        if self._client is None:
            self._client = httpx.Client(timeout=self.timeout_s)
        remote_uri = send_landing_request(self._client, request)
        self._write_descriptor(path, request, dispatched=True)
        return remote_uri

    def _write_descriptor(self, path: str, request, *, dispatched: bool) -> None:
        target = (self.local.root / path).resolve()
        if self.local.root not in target.parents:
            raise SinkError(f"path escapes sink root: {path}")
        sidecar = Path(str(target) + ".landing.json")
        payload = {
            "method": request.method,
            "url": request.url,
            "headers": request.headers,
            "content_length": len(request.body),
            "dispatched": dispatched,
        }
        try:
            sidecar.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            raise SinkError(f"write {sidecar} failed: {exc}") from exc
