import json

import httpx
import pytest
import respx

from app.sinks import HttpSink, LocalSink
from app.sinks.base import SinkError


def test_local_sink_writes_body_and_sidecar(tmp_path):
    sink = LocalSink(tmp_path)
    uri = sink.put(
        "landing/xlsx/2026-11-05/file.xlsx",
        b"PK\x03\x04data",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        {"sha256": "abc", "run_id": "r1", "source_url": "https://example.test/a.xlsx"},
    )
    target = tmp_path / "landing/xlsx/2026-11-05/file.xlsx"
    assert target.read_bytes().startswith(b"PK")
    meta = json.loads((tmp_path / "landing/xlsx/2026-11-05/file.xlsx.meta.json").read_text(encoding="utf-8"))
    assert meta["sha256"] == "abc"
    assert meta["source_url"].endswith("a.xlsx")
    assert uri.startswith("file:")


def test_local_sink_rejects_path_escape(tmp_path):
    sink = LocalSink(tmp_path)
    with pytest.raises(SinkError, match="escapes"):
        sink.put("../outside.txt", b"x", "text/plain", {})


@respx.mock
def test_http_sink_puts_raw_body_and_ingest_headers():
    route = respx.put("https://landing.placeholder.invalid/landing/xlsx/2026-11-05/file.xlsx").mock(
        return_value=httpx.Response(201)
    )
    sink = HttpSink("https://landing.placeholder.invalid", auth_token="t0ken")
    uri = sink.put(
        "landing/xlsx/2026-11-05/file.xlsx",
        b"PK\x03\x04",
        "application/octet-stream",
        {"sha256": "deadbeef", "run_id": "run-1", "source_url": "https://src.example/file.xlsx"},
    )
    assert uri.endswith("/landing/xlsx/2026-11-05/file.xlsx")
    request = route.calls.last.request
    assert request.content == b"PK\x03\x04"
    assert request.headers["X-Ingest-Sha256"] == "deadbeef"
    assert request.headers["X-Ingest-Run-Id"] == "run-1"
    assert request.headers["X-Ingest-Source-Url"] == "https://src.example/file.xlsx"
    assert request.headers["Authorization"] == "Bearer t0ken"


@respx.mock
def test_http_sink_raises_on_error_status():
    respx.put("https://landing.placeholder.invalid/landing/x").mock(return_value=httpx.Response(503, text="nope"))
    sink = HttpSink("https://landing.placeholder.invalid")
    with pytest.raises(SinkError, match="503"):
        sink.put("landing/x", b"body", "text/plain", {"run_id": "r"})
