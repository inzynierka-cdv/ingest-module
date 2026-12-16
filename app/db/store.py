import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db.models import FileRecord, IngestRun, SourceWatermark, utcnow
from app.db.present import as_utc, run_to_dict
from app.domain.artifacts import FetchFailure
from app.domain.errors import DuplicateContent, IngestError, RunInProgress
from app.domain.runs import OpenRun, RunStats, StoredFile


def is_unique_conflict(exc: BaseException) -> bool:
    message = str(getattr(exc, "orig", exc)).lower()
    return "unique" in message or "duplicate" in message


class SqlRunStore:
    def __init__(self, session_factory: sessionmaker, run_lock_ttl_s: int):
        self.session_factory = session_factory
        self.run_lock_ttl_s = run_lock_ttl_s

    def close(self) -> None:
        engine = self.session_factory.kw.get("bind")
        if engine is not None:
            engine.dispose()

    def load_watermark(self, source: str) -> tuple[Any, dict[str, Any]]:
        with self.session_factory() as session:
            watermark = session.get(SourceWatermark, source)
            if watermark is None:
                return None, {}
            return as_utc(watermark.last_success_at), dict(watermark.cursor or {})

    def start_run(self, source: str, trigger: str, *, allow_concurrent: bool = False) -> OpenRun:
        with self.session_factory() as session:
            if not allow_concurrent:
                cutoff = utcnow() - timedelta(seconds=self.run_lock_ttl_s)
                running = session.scalar(
                    select(IngestRun.id).where(
                        IngestRun.source == source,
                        IngestRun.status == "running",
                        IngestRun.trigger != "webhook",
                        IngestRun.started_at > cutoff,
                    )
                )
                if running:
                    raise RunInProgress(f"run {running} for {source!r} is still running")
            started_at = utcnow()
            run = IngestRun(
                id=str(uuid.uuid4()),
                source=source,
                trigger=trigger,
                status="running",
                started_at=started_at,
            )
            session.add(run)
            session.commit()
            return OpenRun(id=run.id, source=source, started_at=started_at)

    def already_landed(self, source: str, sha256: str, source_url: str | None = None) -> bool:
        """The content was landed for the source; with source_url, landed (or copied) from that URL."""
        conditions = [FileRecord.source == source, FileRecord.sha256 == sha256]
        if source_url is None:
            conditions.append(FileRecord.status == "landed")
        else:
            conditions += [FileRecord.status.in_(("landed", "landed_copy")), FileRecord.source_url == source_url]
        with self.session_factory() as session:
            return session.scalar(select(FileRecord.id).where(*conditions).limit(1)) is not None

    def save_file(self, draft: StoredFile) -> None:
        with self.session_factory() as session:
            session.add(_row(draft))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                if is_unique_conflict(exc):
                    raise DuplicateContent(str(getattr(exc, "orig", exc))) from exc
                raise

    def save_fetch_failures(self, run: OpenRun, failures: list[FetchFailure]) -> None:
        if not failures:
            return
        with self.session_factory() as session:
            for failure in failures:
                session.add(FileRecord(
                    run_id=run.id,
                    source=run.source,
                    dataset=failure.dataset,
                    status="fetch_failed",
                    sha256="",
                    size_bytes=0,
                    original_filename=failure.filename,
                    source_url=failure.url,
                    error=failure.error,
                ))
            session.commit()

    def complete_run(
        self,
        run: OpenRun,
        stats: RunStats,
        error: str | None,
        new_cursor: dict[str, Any] | None,
        *,
        status: str,
        advance_watermark: bool,
    ) -> dict[str, Any]:
        finished = utcnow()
        with self.session_factory() as session:
            db_run = session.get(IngestRun, run.id)
            if db_run is None:
                raise IngestError(f"run {run.id} disappeared before it could be finished")
            db_run.status = status
            db_run.finished_at = finished
            db_run.error = error
            db_run.files_landed = stats.landed
            db_run.files_skipped = stats.skipped
            db_run.files_not_modified = stats.not_modified
            db_run.files_quarantined = stats.quarantined
            db_run.files_failed = stats.failed + stats.fetch_failed
            if advance_watermark:
                watermark = session.get(SourceWatermark, run.source) or SourceWatermark(
                    source=run.source, cursor={}
                )
                watermark.last_success_at = finished
                watermark.last_run_id = run.id
                if new_cursor is not None:
                    watermark.cursor = new_cursor
                session.add(watermark)
            session.commit()
            files = session.scalars(
                select(FileRecord).where(FileRecord.run_id == run.id).order_by(FileRecord.id)
            ).all()
            return run_to_dict(db_run, list(files))

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.session_factory() as session:
            run = session.get(IngestRun, run_id)
            if run is None:
                return None
            files = session.scalars(
                select(FileRecord).where(FileRecord.run_id == run_id).order_by(FileRecord.id)
            ).all()
            return run_to_dict(run, list(files))

    def list_runs(self, source: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.session_factory() as session:
            query = select(IngestRun).order_by(IngestRun.started_at.desc()).limit(limit)
            if source:
                query = query.where(IngestRun.source == source)
            return [run_to_dict(row) for row in session.scalars(query)]


def _row(draft: StoredFile) -> FileRecord:
    return FileRecord(
        run_id=draft.run_id,
        source=draft.source,
        dataset=draft.dataset,
        sha256=draft.sha256,
        size_bytes=draft.size_bytes,
        content_type=draft.content_type,
        original_filename=draft.original_filename,
        source_url=draft.source_url,
        status=draft.status,
        object_path=draft.object_path,
        object_uri=draft.object_uri,
        error=draft.error,
    )
