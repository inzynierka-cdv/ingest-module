from datetime import datetime, timezone
from typing import Any

from app.db.models import FileRecord, IngestRun


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def isoformat(dt: datetime | None) -> str | None:
    dt = as_utc(dt)
    return dt.isoformat() if dt else None


def run_to_dict(run: IngestRun, files: list[FileRecord] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": run.id,
        "source": run.source,
        "trigger": run.trigger,
        "status": run.status,
        "started_at": isoformat(run.started_at),
        "finished_at": isoformat(run.finished_at),
        "files_landed": run.files_landed,
        "files_skipped": run.files_skipped,
        "files_not_modified": run.files_not_modified,
        "files_quarantined": run.files_quarantined,
        "files_failed": run.files_failed,
        "error": run.error,
    }
    if files is not None:
        data["files"] = [
            {
                "status": f.status,
                "dataset": f.dataset,
                "original_filename": f.original_filename,
                "source_url": f.source_url,
                "sha256": f.sha256,
                "size_bytes": f.size_bytes,
                "object_path": f.object_path,
                "object_uri": f.object_uri,
                "error": f.error,
            }
            for f in files
        ]
    return data
