import hmac
import os
from typing import Mapping

from fastapi import Header, HTTPException, Request


class EnvironSecrets:
    def __init__(self, environ: Mapping[str, str] | None = None):
        self._environ = os.environ if environ is None else environ

    def get(self, name: str) -> str | None:
        return self._environ.get(name)


def authorization_ok(authorization: str | None, expected: str | None) -> bool:
    """Public routes pass when no token is configured. Otherwise the header must match exactly."""
    if not expected:
        return True
    if not authorization:
        return False
    return hmac.compare_digest(authorization, f"Bearer {expected}")


def require_token(request: Request, authorization: str | None = Header(default=None)) -> None:
    expected = request.app.state.runner.settings.ingest_api_token
    if not authorization_ok(authorization, expected):
        raise HTTPException(status_code=401, detail="invalid or missing bearer token")
