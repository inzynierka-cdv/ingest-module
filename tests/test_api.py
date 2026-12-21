import httpx
import respx
from fastapi.testclient import TestClient

from app.main import create_app
from app.domain.webhooks import sign
from tests.conftest import XLSX_BYTES, fixture_text, make_runner


def test_health(runner):
    with TestClient(create_app(runner)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["sink"] == "local"
    assert body["sources"]["xlsx"]["pull"] is True
    assert body["sources"]["example_push"]["webhook"] is True
    assert body["sources"]["example_push"]["enabled"] is False


@respx.mock
def test_pull_and_get_run(runner):
    respx.get("https://funduszeeuropejskie.gov.pl/aktualne-nabory/").mock(
        return_value=httpx.Response(200, text=fixture_text("xlsx_index.html"))
    )
    respx.get("https://funduszeeuropejskie.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES)
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg")
    )
    for name, contract in list(runner.contracts.items()):
        if name != "xlsx":
            runner.contracts[name] = contract.model_copy(update={"enabled": False})
    with TestClient(create_app(runner)) as client:
        pulled = client.post("/pull", params={"all_sources": "true"})
        assert pulled.status_code == 200
        payload = pulled.json()
        assert payload["status"] == "success"
        assert [item["source"] for item in payload["sources"]] == ["xlsx"]
        run = client.get(f"/runs/{payload['sources'][0]['id']}")
        assert run.status_code == 200
        assert len(run.json()["files"]) == 2
        listed = client.get("/runs", params={"source": "xlsx"})
        assert listed.status_code == 200
        assert listed.json()[0]["id"] == payload["sources"][0]["id"]


def test_pull_skips_disabled_and_push_only(runner):
    for name, contract in list(runner.contracts.items()):
        runner.contracts[name] = contract.model_copy(update={"enabled": False})
    with TestClient(create_app(runner)) as client:
        response = client.post("/pull", params={"all_sources": "true"})
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["sources"] == []


def test_bearer_token_required(settings):
    locked = settings.model_copy(update={"ingest_api_token": "s3cret"})
    runner = make_runner(locked)
    with TestClient(create_app(runner)) as client:
        assert client.post("/pull", params={"all_sources": "true"}).status_code == 401
        assert client.get("/runs").status_code == 401
        ok_headers = {"Authorization": "Bearer s3cret"}
        # source is valid but we don't mock HTTP; unknown token already covered
        denied = client.get("/health")
        assert denied.status_code == 200  # health stays public
        listed = client.get("/runs", headers=ok_headers)
        assert listed.status_code == 200


def test_webhook_hmac(runner, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET_EXAMPLE", "hook-secret")
    runner.contracts["example_push"] = runner.contracts["example_push"].model_copy(update={"enabled": True})
    body = b'{"hello":"world"}'
    with TestClient(create_app(runner)) as client:
        missing = client.post("/webhooks/example_push", content=body, headers={"Content-Type": "application/json"})
        assert missing.status_code == 401
        bad = client.post(
            "/webhooks/example_push",
            content=body,
            headers={"Content-Type": "application/json", "X-Signature": sign("wrong", body)},
        )
        assert bad.status_code == 401
        ok = client.post(
            "/webhooks/example_push",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Signature": sign("hook-secret", body),
                "X-Filename": "event.json",
            },
        )
        assert ok.status_code == 202
        assert ok.json()["status"] == "success"
        assert ok.json()["files_landed"] == 1


def test_webhook_unknown_source(runner):
    with TestClient(create_app(runner)) as client:
        assert client.post("/webhooks/xlsx", content=b"{}").status_code == 404


def test_failed_pull_returns_502(settings):
    class Boom:
        def fetch(self, ctx):
            raise RuntimeError("upstream down")

    runner = make_runner(settings, connectors={"mfipr_xlsx": Boom})
    with TestClient(create_app(runner)) as client:
        response = client.post("/pull", params={"all_sources": "true"})
    assert response.status_code == 502
    body = response.json()
    assert body["status"] == "failed"
    assert body["sources"][0]["source"] == "xlsx"
    assert "upstream down" in body["sources"][0]["error"]


def recording_runner(settings, pulled: list[str]):
    """Runner whose xlsx, portal and feng connectors land nothing and record which source ran."""

    class Quiet:
        def fetch(self, ctx):
            pulled.append(ctx.contract.name)
            return iter(())

    return make_runner(settings, connectors={name: Quiet for name in ("mfipr_xlsx", "mfipr_portal", "feng")})


def test_pull_one_source(settings):
    pulled: list[str] = []
    with TestClient(create_app(recording_runner(settings, pulled))) as client:
        response = client.post("/pull", params={"source": "portal", "trigger": "schedule"})
    assert response.status_code == 200
    assert [item["source"] for item in response.json()["sources"]] == ["portal"]
    assert pulled == ["portal"]


def test_pull_repeated_source_runs_each_once_in_order(settings):
    pulled: list[str] = []
    with TestClient(create_app(recording_runner(settings, pulled))) as client:
        response = client.post("/pull", params=[("source", "feng"), ("source", "xlsx"), ("source", "feng")])
    assert response.status_code == 200
    assert pulled == ["feng", "xlsx"]


def test_pull_all_sources_runs_every_pullable_source(settings):
    pulled: list[str] = []
    with TestClient(create_app(recording_runner(settings, pulled))) as client:
        response = client.post("/pull", params={"all_sources": "true"})
    assert response.status_code == 200
    assert sorted(pulled) == ["feng", "portal", "xlsx"]


def test_pull_needs_exactly_one_of_source_and_all_sources(settings):
    pulled: list[str] = []
    with TestClient(create_app(recording_runner(settings, pulled))) as client:
        assert client.post("/pull").status_code == 422
        assert client.post("/pull", params={"all_sources": "false"}).status_code == 422
        assert client.post("/pull", params={"all_sources": "true", "source": "xlsx"}).status_code == 422
    assert pulled == []


def test_pull_rejects_unknown_or_unpullable_source_before_running_any(settings):
    pulled: list[str] = []
    with TestClient(create_app(recording_runner(settings, pulled))) as client:
        unknown = client.post("/pull", params=[("source", "xlsx"), ("source", "nope")])
        assert unknown.status_code == 404
        assert "'nope'" in unknown.json()["detail"]
        assert client.post("/pull", params={"source": "example_push"}).status_code == 409  # disabled
        assert client.post("/pull", params={"source": "bzp"}).status_code == 409  # no connector registered
    assert pulled == []
