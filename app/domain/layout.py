from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from app.domain.artifacts import RawArtifact
from app.domain.filenames import safe_filename

LANDING = "landing"
QUARANTINE = "quarantine"


def unique_name(name: str, used: set[str]) -> str:
    candidate, n = name, 1
    while candidate in used:
        path = PurePosixPath(name)
        candidate = f"{path.stem}_{n}{path.suffix}"
        n += 1
    used.add(candidate)
    return candidate


def stored_filename(started_at: datetime, original: str, used: set[str]) -> str:
    return unique_name(f"{started_at:%Y%m%dT%H%M%SZ}_{safe_filename(original)}", used)


def object_path(zone: str, source: str, day: str, name: str) -> str:
    return f"{zone}/{source}/{day}/{name}"


def artifact_metadata(source: str, run_id: str, sha256: str, artifact: RawArtifact) -> dict[str, str]:
    raw = {
        "source": source,
        "run_id": run_id,
        "sha256": sha256,
        "format": artifact.format,
        "dataset": artifact.dataset,
        "source_url": artifact.source_url,
        "original_filename": artifact.filename,
        **artifact.meta,
    }
    return {key: value for key, value in raw.items() if value}


def forget_http_validator(cursor: dict[str, Any] | None, url: str | None) -> None:
    """Drop a conditional-GET validator so the next run fetches the URL again.

    A missing ``http`` key is left untouched: ``dict.get`` returns a throwaway mapping.
    """
    if cursor and url:
        cursor.get("http", {}).pop(url, None)
