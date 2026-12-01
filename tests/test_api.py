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
    respx.get("https://www.funduszeunijne.gov.pl/aktualne-nabory").mock(
        return_value=httpx.Response(200, text=fixture_text("xlsx_index.html"))
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES)
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg")
    )
    for name, contract in list(runner.contracts.items()):
        if name != "xlsx":
            runner.contracts[name] = contract.model_copy(update={"enabled": False})
    with TestClient(create_app(runner)) as client:
        pulled = client.post("/pull")
        assert pulled.status_code == 200
        payload = pulled.json()
        assert payload["status"] == "success"
        assert [item["source"] for item in payload["sources"]] == ["xlsx"]
        run = client.get(f"/runs/{payload['sources'][0]['id']}")
        assert run.status_code == 200
        assert len(run.json()["files"]) == 3
        listed = client.get("/runs", params={"source": "xlsx"})
        assert listed.status_code == 200
        assert listed.json()[0]["id"] == payload["sources"][0]["id"]


def test_pull_skips_disabled_and_push_only(runner):
    for name, contract in list(runner.contracts.items()):
        runner.contracts[name] = contract.model_copy(update={"enabled": False})
    with TestClient(create_app(runner)) as client:
        response = client.post("/pull")
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["sources"] == []


def test_bearer_token_required(settings):
    locked = settings.model_copy(update={"ingest_api_token": "s3cret"})
    runner = make_runner(locked)
    with TestClient(create_app(runner)) as client:
        assert client.post("/pull").status_code == 401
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
        response = client.post("/pull")
    assert response.status_code == 502
    body = response.json()
    assert body["status"] == "failed"
    assert body["sources"][0]["source"] == "xlsx"
    assert "upstream down" in body["sources"][0]["error"]
