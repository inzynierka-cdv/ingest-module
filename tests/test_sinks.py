import json

import httpx
import pytest
import respx

from app.sinks import HttpSink, LocalSink, PreparingSink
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
def test_preparing_sink_writes_the_put_and_does_not_send_it(tmp_path):
    route = respx.put("https://landing.placeholder.invalid/landing/xlsx/2026-11-05/file.xlsx").mock(
        return_value=httpx.Response(201)
    )
    sink = PreparingSink(
        LocalSink(tmp_path),
        "https://landing.placeholder.invalid",
        auth_token="t0ken",
        dispatch=False,
    )
    uri = sink.put(
        "landing/xlsx/2026-11-05/file.xlsx",
        b"PK\x03\x04",
        "application/octet-stream",
        {"sha256": "abc", "run_id": "r1"},
    )
    assert uri.startswith("file:")
    assert route.call_count == 0
    body = (tmp_path / "landing/xlsx/2026-11-05/file.xlsx").read_bytes()
    assert body == b"PK\x03\x04"
    prepared = json.loads(
        (tmp_path / "landing/xlsx/2026-11-05/file.xlsx.landing.json").read_text(encoding="utf-8")
    )
    assert prepared["method"] == "PUT"
    assert prepared["url"].endswith("/landing/xlsx/2026-11-05/file.xlsx")
    assert prepared["headers"]["X-Ingest-Sha256"] == "abc"
    assert prepared["headers"]["Authorization"] == "Bearer t0ken"
    assert prepared["content_length"] == 4
    assert prepared["dispatched"] is False


@respx.mock
def test_preparing_sink_sends_when_a_real_bucket_is_configured(tmp_path):
    route = respx.put("https://bucket.example/landing/xlsx/file.xlsx").mock(return_value=httpx.Response(201))
    sink = PreparingSink(
        LocalSink(tmp_path),
        "https://bucket.example",
        dispatch=True,
    )
    uri = sink.put("landing/xlsx/file.xlsx", b"body", "text/plain", {"run_id": "r"})
    assert uri == "https://bucket.example/landing/xlsx/file.xlsx"
    assert route.call_count == 1
    assert route.calls.last.request.content == b"body"
    prepared = json.loads((tmp_path / "landing/xlsx/file.xlsx.landing.json").read_text(encoding="utf-8"))
    assert prepared["dispatched"] is True


@respx.mock
def test_http_sink_raises_on_error_status():
    respx.put("https://landing.placeholder.invalid/landing/x").mock(return_value=httpx.Response(503, text="nope"))
    sink = HttpSink("https://landing.placeholder.invalid")
    with pytest.raises(SinkError, match="503"):
        sink.put("landing/x", b"body", "text/plain", {"run_id": "r"})
