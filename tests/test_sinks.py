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


class _FakeBlob:
    def __init__(self, uploads, name, fail=False):
        self.uploads, self.name, self.fail, self.metadata = uploads, name, fail, None

    def upload_from_string(self, body, content_type, if_generation_match):
        if self.fail:
            from google.api_core.exceptions import PreconditionFailed

            raise PreconditionFailed("object exists")
        self.uploads.append((self.name, body, content_type, self.metadata, if_generation_match))


class _FakeBucket:
    def __init__(self, name, fail=False):
        self.name, self.fail, self.uploads = name, fail, []

    def blob(self, name):
        return _FakeBlob(self.uploads, name, self.fail)


class _FakeClient:
    def __init__(self, bucket):
        self._bucket = bucket

    def bucket(self, name):
        assert name == self._bucket.name
        return self._bucket


def test_gcs_sink_uploads_create_only_with_metadata():
    from app.sinks import GcsSink

    bucket = _FakeBucket("p-landing")
    uri = GcsSink("p-landing", client=_FakeClient(bucket)).put(
        "landing/xlsx/2026-11-05/file.xlsx", b"PK\x03\x04", "application/octet-stream", {"sha256": "abc"}
    )
    assert uri == "gs://p-landing/landing/xlsx/2026-11-05/file.xlsx"
    assert bucket.uploads == [
        ("landing/xlsx/2026-11-05/file.xlsx", b"PK\x03\x04", "application/octet-stream", {"sha256": "abc"}, 0)
    ]


def test_gcs_sink_wraps_api_errors():
    from app.sinks import GcsSink

    sink = GcsSink("p-landing", client=_FakeClient(_FakeBucket("p-landing", fail=True)))
    with pytest.raises(SinkError, match="gs://p-landing/landing/x"):
        sink.put("landing/x", b"x", "text/plain", {})
