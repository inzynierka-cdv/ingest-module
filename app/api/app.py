from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.api.security import EnvironSecrets, require_token
from app.application.ports import SecretSource
from app.application.runner import IngestRunner
from app.bootstrap import build_runner
from app.config import get_settings
from app.domain.errors import SourceNotFound, SourceUnavailable
from app.domain.webhooks import verify_signature


def create_app(runner: IngestRunner | None = None, secrets: SecretSource | None = None) -> FastAPI:
    secret_source = secrets or EnvironSecrets()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runner = runner or build_runner(get_settings())
        try:
            yield
        finally:
            app.state.runner.close()

    app = FastAPI(title="ingest-module", version="0.1.0", lifespan=lifespan)

    def get_runner(request: Request) -> IngestRunner:
        return request.app.state.runner

    @app.get("/health")
    def health(current: IngestRunner = Depends(get_runner)) -> dict:
        return {
            "status": "ok",
            "sink": current.settings.sink,
            "sources": {
                name: {"enabled": c.enabled, "pull": bool(c.connector), "webhook": c.webhook is not None}
                for name, c in current.contracts.items()
            },
        }

    @app.post("/pull", dependencies=[Depends(require_token)])
    async def pull(
        source: list[str] | None = Query(
            default=None, description="Source to pull; repeat to pull several, one after another."
        ),
        all_sources: bool = Query(default=False, description="Pull every enabled source with a connector."),
        trigger: Literal["schedule", "manual"] = Query(default="manual"),
        current: IngestRunner = Depends(get_runner),
    ) -> JSONResponse:
        if all_sources == bool(source):
            raise HTTPException(status_code=422, detail="pass either source=<name> (repeatable) or all_sources=true")
        try:
            result = await run_in_threadpool(current.pull_many, None if all_sources else source, trigger)
        except SourceNotFound as exc:
            raise HTTPException(status_code=404, detail=f"unknown source {exc.args[0]!r}") from exc
        except SourceUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Non-2xx when any source failed so Cloud Scheduler records the failure and retries.
        return JSONResponse(result, status_code=502 if result["status"] == "failed" else 200)

    @app.post("/webhooks/{source}")
    async def webhook(
        source: str,
        request: Request,
        x_filename: str | None = Header(default=None),
        current: IngestRunner = Depends(get_runner),
    ) -> JSONResponse:
        contract = current.contracts.get(source)
        if contract is None or contract.webhook is None or not contract.enabled:
            raise HTTPException(status_code=404, detail=f"no webhook for source {source!r}")
        secret = secret_source.get(contract.webhook.secret_env)
        if not secret:
            raise HTTPException(status_code=503, detail="webhook secret not configured")
        body = await request.body()
        if not verify_signature(secret, body, request.headers.get(contract.webhook.signature_header)):
            raise HTTPException(status_code=401, detail="invalid signature")
        result = await run_in_threadpool(
            current.push, source, body, request.headers.get("content-type"), x_filename
        )
        return JSONResponse(result, status_code=202 if result["status"] != "failed" else 502)

    @app.get("/runs", dependencies=[Depends(require_token)])
    def list_runs(
        source: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
        current: IngestRunner = Depends(get_runner),
    ) -> list[dict]:
        return current.list_runs(source, limit)

    @app.get("/runs/{run_id}", dependencies=[Depends(require_token)])
    def get_run(run_id: str, current: IngestRunner = Depends(get_runner)) -> dict:
        found = current.get_run(run_id)
        if found is None:
            raise HTTPException(status_code=404, detail="run not found")
        return found

    return app
