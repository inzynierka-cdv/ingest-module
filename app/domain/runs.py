from dataclasses import dataclass
from datetime import datetime


@dataclass
class RunStats:
    landed: int = 0
    skipped: int = 0
    not_modified: int = 0
    quarantined: int = 0
    failed: int = 0
    fetch_failed: int = 0


@dataclass(frozen=True)
class OpenRun:
    """Identifiers copied out of the session so later steps do not touch a detached row."""

    id: str
    source: str
    started_at: datetime


@dataclass
class StoredFile:
    run_id: str
    source: str
    dataset: str | None
    sha256: str
    size_bytes: int
    content_type: str | None
    original_filename: str
    source_url: str | None
    status: str
    object_path: str | None = None
    object_uri: str | None = None
    error: str | None = None


def resolve_run_status(stats: RunStats, error: str | None) -> str:
    if error:
        return "failed"
    if stats.failed or stats.fetch_failed or stats.quarantined:
        return "partial"
    return "success"


def resolve_batch_status(statuses: list[str]) -> str:
    """One failed source fails the batch. Partial is reported only when nothing failed."""
    if any(status == "failed" for status in statuses):
        return "failed"
    if any(status == "partial" for status in statuses):
        return "partial"
    return "success"


def should_advance_watermark(error: str | None, sink_failures: int) -> bool:
    """Sink failures must be retried. Fetch failures stay out of the cursor, so they do not block it."""
    return error is None and sink_failures == 0
