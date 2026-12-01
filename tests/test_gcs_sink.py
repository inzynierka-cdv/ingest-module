import pytest
from google.api_core import exceptions as gexc
from google.auth import exceptions as auth_exc

from app.config import Settings
from app.sinks import GcsSink, build_sink
from app.sinks.base import SinkError


class FakeBlob:
    def __init__(self, store: dict, name: str, fail: Exception | None):
        self._store = store
        self.name = name
        self._fail = fail
        self.metadata: dict[str, str] | None = None

    def upload_from_string(self, body, content_type=None, if_generation_match=None, timeout=None):
        if self._fail is not None:
            raise self._fail
        if if_generation_match == 0 and self.name in self._store:
            raise gexc.PreconditionFailed("object exists")
        self._store[self.name] = {
            "body": body,
            "content_type": content_type,
            "metadata": self.metadata,
            "if_generation_match": if_generation_match,
            "timeout": timeout,
        }


class FakeBucket:
    def __init__(self, store: dict, fail: Exception | None):
        self._store = store
        self._fail = fail

    def blob(self, name: str) -> FakeBlob:
        return FakeBlob(self._store, name, self._fail)


class FakeClient:
    def __init__(self, fail: Exception | None = None):
        self.store: dict = {}
        self.bucket_names: list[str] = []
        self._fail = fail

    def bucket(self, name: str) -> FakeBucket:
        self.bucket_names.append(name)
        return FakeBucket(self.store, self._fail)

    def close(self) -> None:
        pass


def test_put_creates_object_and_returns_gs_uri():
    client = FakeClient()
    sink = GcsSink("inzynierka-cdv-landing", client=client)
    uri = sink.put(
        "landing/xlsx/2026-11-22/file.xlsx",
        b"PK\x03\x04",
        "application/octet-stream",
        {"sha256": "abc", "run_id": "r1"},
    )
    assert uri == "gs://inzynierka-cdv-landing/landing/xlsx/2026-11-22/file.xlsx"
    assert client.bucket_names == ["inzynierka-cdv-landing"]
    stored = client.store["landing/xlsx/2026-11-22/file.xlsx"]
    assert stored["body"] == b"PK\x03\x04"
    assert stored["content_type"] == "application/octet-stream"
    assert stored["metadata"] == {"sha256": "abc", "run_id": "r1"}


def test_put_never_overwrites_an_existing_object():
    client = FakeClient()
    sink = GcsSink("b", client=client)
    sink.put("landing/x/2026-11-22/a.json", b"{}", "application/json", {})
    assert client.store["landing/x/2026-11-22/a.json"]["if_generation_match"] == 0
    with pytest.raises(SinkError, match="never overwritten"):
        sink.put("landing/x/2026-11-22/a.json", b"{}", "application/json", {})


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (gexc.Forbidden("denied"), "no permission"),
        (gexc.ServiceUnavailable("down"), "failed"),
        (auth_exc.DefaultCredentialsError("no adc"), "failed"),
        (ConnectionError("reset"), "failed"),
    ],
)
def test_gcs_failures_become_sink_errors(error, expected):
    sink = GcsSink("b", client=FakeClient(fail=error))
    with pytest.raises(SinkError, match=expected):
        sink.put("landing/x/2026-11-22/a.json", b"{}", "application/json", {})


def test_build_sink_requires_a_bucket_for_gcs():
    settings = Settings(_env_file=None, sink="gcs", gcs_bucket=None)
    with pytest.raises(ValueError, match="GCS_BUCKET"):
        build_sink(settings)


def test_settings_read_terraform_env_names(monkeypatch):
    # On the VM /etc/app/config.env (Terraform) provides BUCKET_NAME / PROJECT_ID
    monkeypatch.setenv("BUCKET_NAME", "tf-landing")
    monkeypatch.setenv("PROJECT_ID", "tf-project")
    settings = Settings(_env_file=None)
    assert settings.gcs_bucket == "tf-landing"
    assert settings.gcp_project == "tf-project"


def test_settings_still_read_legacy_env_names(monkeypatch):
    monkeypatch.setenv("GCS_BUCKET", "legacy-landing")
    monkeypatch.setenv("GCP_PROJECT", "legacy-project")
    settings = Settings(_env_file=None)
    assert settings.gcs_bucket == "legacy-landing"
    assert settings.gcp_project == "legacy-project"
