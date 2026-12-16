from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from app.domain.artifacts import RawArtifact
from app.domain.filenames import safe_filename

LANDING = "landing"
QUARANTINE = "quarantine"


def unique_name(name: str, used: set[str]) -> str:
    """A name not used yet in this run, ignoring case: a local sink on Windows or macOS would write
    Regulamin.docx and regulamin.docx to one file."""
    candidate, n = name, 1
    while candidate.lower() in used:
        path = PurePosixPath(name)
        candidate = f"{path.stem}_{n}{path.suffix}"
        n += 1
    used.add(candidate.lower())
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

    Also drops the URL's ``fetched`` date (connectors that fetch a URL once per a number of days, such as
    call_documents), so a quarantined download is retried by the next run, not weeks later.
    A missing key is left untouched: ``dict.get`` returns a throwaway mapping.
    """
    if cursor and url:
        cursor.get("http", {}).pop(url, None)
        cursor.get("fetched", {}).pop(url, None)
