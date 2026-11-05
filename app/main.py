import hmac
import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.bootstrap import build_runner, configure_logging
from app.config import get_settings
from app.services.errors import RunInProgress, SourceNotFound, SourceUnavailable
from app.services.runner import IngestRunner
from app.services.webhooks import verify_signature

configure_logging()


def create_app(runner: IngestRunner | None = None) -> FastAPI:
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

    def require_token(request: Request, authorization: str | None = Header(default=None)) -> None:
        expected = request.app.state.runner.settings.ingest_api_token
        if not expected:
            return
        if not authorization or not hmac.compare_digest(authorization, f"Bearer {expected}"):
            raise HTTPException(status_code=401, detail="invalid or missing bearer token")

    @app.get("/health")
    def health(runner: IngestRunner = Depends(get_runner)) -> dict:
        return {
            "status": "ok",
            "sink": runner.settings.sink,
            "sources": {
                name: {"enabled": c.enabled, "pull": bool(c.connector), "webhook": c.webhook is not None}
                for name, c in runner.contracts.items()
            },
        }

    @app.post("/pull/{source}", dependencies=[Depends(require_token)])
    async def pull(
        source: str,
        trigger: Literal["schedule", "manual"] = Query(default="manual"),
        runner: IngestRunner = Depends(get_runner),
    ) -> JSONResponse:
        try:
            result = await run_in_threadpool(runner.pull, source, trigger)
        except SourceNotFound:
            raise HTTPException(status_code=404, detail=f"unknown source {source!r}")
        except SourceUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except RunInProgress as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        # Non-2xx on failure so Cloud Scheduler records the failure and retries.
        return JSONResponse(result, status_code=502 if result["status"] == "failed" else 200)

    @app.post("/webhooks/{source}")
    async def webhook(
        source: str,
        request: Request,
        x_filename: str | None = Header(default=None),
        runner: IngestRunner = Depends(get_runner),
    ) -> JSONResponse:
        contract = runner.contracts.get(source)
        if contract is None or contract.webhook is None or not contract.enabled:
            raise HTTPException(status_code=404, detail=f"no webhook for source {source!r}")
        secret = os.getenv(contract.webhook.secret_env)
        if not secret:
            raise HTTPException(status_code=503, detail="webhook secret not configured")
        body = await request.body()
        if not verify_signature(secret, body, request.headers.get(contract.webhook.signature_header)):
            raise HTTPException(status_code=401, detail="invalid signature")
        result = await run_in_threadpool(
            runner.push, source, body, request.headers.get("content-type"), x_filename
        )
        return JSONResponse(result, status_code=202 if result["status"] != "failed" else 502)

    @app.get("/runs", dependencies=[Depends(require_token)])
    def list_runs(
        source: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
        runner: IngestRunner = Depends(get_runner),
    ) -> list[dict]:
        return runner.list_runs(source, limit)

    @app.get("/runs/{run_id}", dependencies=[Depends(require_token)])
    def get_run(run_id: str, runner: IngestRunner = Depends(get_runner)) -> dict:
        run = runner.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return run

    return app


app = create_app()
