import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.connectors.base import Connector, FetchContext, RawArtifact
from app.connectors.registry import CONNECTORS
from app.connectors.util import FORMAT_CONTENT_TYPES, detect_format, safe_filename
from app.contracts import SourceContract
from app.db.models import FileRecord, IngestRun, SourceWatermark, utcnow
from app.http_client import HttpFetcher
from app.services.errors import IngestError, RunInProgress, SourceNotFound, SourceUnavailable
from app.services.present import as_utc, run_to_dict
from app.services.validation import validate_artifact
from app.sinks.base import Sink, SinkError

log = logging.getLogger(__name__)

ConnectorFactory = Callable[[], Connector]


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


def _is_unique_conflict(exc: IntegrityError) -> bool:
    message = str(getattr(exc, "orig", exc)).lower()
    return "unique" in message or "duplicate" in message


class IngestRunner:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker,
        sink: Sink,
        contracts: dict[str, SourceContract],
        fetcher_factory: Callable[[SourceContract], HttpFetcher] | None = None,
        connectors: dict[str, ConnectorFactory] | None = None,
    ):
        self.settings = settings
        self.session_factory = session_factory
        self.sink = sink
        self.contracts = contracts
        self.fetcher_factory = fetcher_factory or (
            lambda c: HttpFetcher.from_settings(settings, delay_s=c.rate_limit_delay_s)
        )
        self.connectors: dict[str, ConnectorFactory] = (
            connectors if connectors is not None else CONNECTORS
        )

    def close(self) -> None:
        engine = self.session_factory.kw.get("bind")
        if engine is not None:
            engine.dispose()
        close = getattr(self.sink, "close", None)
        if callable(close):
            close()

    def contract(self, source: str) -> SourceContract:
        found = self.contracts.get(source)
        if found is None:
            raise SourceNotFound(source)
        return found

    def pull(self, source: str, trigger: str = "manual") -> dict[str, Any]:
        contract = self.contract(source)
        if not contract.enabled:
            raise SourceUnavailable(f"source {source!r} is disabled")
        if not contract.connector:
            raise SourceUnavailable(f"source {source!r} is push-only (no connector)")
        connector_cls = self.connectors.get(contract.connector)
        if connector_cls is None:
            raise SourceUnavailable(f"unknown connector {contract.connector!r}")

        run = self._start_run(source, trigger)
        stats = RunStats()
        used_names: set[str] = set()
        error: str | None = None
        ctx: FetchContext | None = None
        try:
            since, cursor = self._load_watermark(source)
            fetcher = self.fetcher_factory(contract)
            ctx = FetchContext(contract=contract, http=fetcher, since=since, cursor=cursor)
            with fetcher:
                for artifact in connector_cls().fetch(ctx):
                    self._handle_artifact(run, contract, artifact, stats, used_names, ctx.new_cursor)
        except Exception as exc:  # noqa: BLE001 - any connector failure must end up in the run log
            log.exception("pull %s failed", source)
            error = f"{type(exc).__name__}: {exc}"
        if ctx is not None:
            stats.not_modified = len(ctx.not_modified)
            self._record_fetch_failures(run, ctx, stats)
        return self._finish_run(run, stats, error, new_cursor=ctx.new_cursor if ctx else None)

    def push(
        self,
        source: str,
        body: bytes,
        content_type: str | None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        contract = self.contract(source)
        if not contract.enabled or contract.webhook is None:
            raise SourceUnavailable(f"source {source!r} does not accept webhooks")
        fmt = detect_format(filename, content_type)
        artifact = RawArtifact(
            body=body,
            filename=filename or f"payload.{fmt}",
            format=fmt,
            content_type=content_type or FORMAT_CONTENT_TYPES[fmt],
        )
        run = self._start_run(source, "webhook", allow_concurrent=True)
        stats = RunStats()
        error: str | None = None
        try:
            self._handle_artifact(run, contract, artifact, stats, set(), None)
        except Exception as exc:  # noqa: BLE001 - a push must always close the run log
            log.exception("push %s failed", source)
            error = f"{type(exc).__name__}: {exc}"
        return self._finish_run(run, stats, error, new_cursor=None)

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

    def _load_watermark(self, source: str) -> tuple[datetime | None, dict[str, Any]]:
        with self.session_factory() as session:
            watermark = session.get(SourceWatermark, source)
            if watermark is None:
                return None, {}
            return as_utc(watermark.last_success_at), dict(watermark.cursor or {})

    def _start_run(self, source: str, trigger: str, allow_concurrent: bool = False) -> OpenRun:
        with self.session_factory() as session:
            if not allow_concurrent:
                cutoff = utcnow() - timedelta(seconds=self.settings.run_lock_ttl_s)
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

    def _handle_artifact(
        self,
        run: OpenRun,
        contract: SourceContract,
        artifact: RawArtifact,
        stats: RunStats,
        used_names: set[str],
        new_cursor: dict[str, Any] | None = None,
    ) -> None:
        source = contract.name
        sha256 = hashlib.sha256(artifact.body).hexdigest()
        name = self._unique_name(
            f"{run.started_at:%Y%m%dT%H%M%SZ}_{safe_filename(artifact.filename)}",
            used_names,
        )
        day = f"{run.started_at:%Y-%m-%d}"
        metadata = _metadata(source, run.id, sha256, artifact)
        record = FileRecord(
            run_id=run.id,
            source=source,
            dataset=artifact.dataset,
            sha256=sha256,
            size_bytes=len(artifact.body),
            content_type=artifact.content_type,
            original_filename=artifact.filename,
            source_url=artifact.source_url,
        )

        reason = validate_artifact(artifact, contract)
        object_path: str | None = None
        object_uri: str | None = None
        if reason:
            # Challenge pages / truncated files often still send ETags; drop them so the next
            # run retries the real object instead of treating the bad response as current.
            if new_cursor and artifact.source_url:
                new_cursor.get("http", {}).pop(artifact.source_url, None)
            object_path = f"quarantine/{source}/{day}/{name}"
            record.object_path = object_path
            report = {
                **metadata,
                "reason": reason,
                "quarantined_at": utcnow().isoformat(),
                "content_type": artifact.content_type,
                "size_bytes": len(artifact.body),
            }
            try:
                object_uri = self.sink.put(
                    object_path,
                    artifact.body,
                    artifact.content_type,
                    {**metadata, "quarantine_reason": reason},
                )
                self.sink.put(
                    object_path + ".error.json",
                    json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"),
                    "application/json",
                    {"source": source, "run_id": run.id},
                )
                record.status, record.error = "quarantined", reason
                stats.quarantined += 1
            except SinkError as exc:
                record.status, record.error = "failed", f"quarantine write failed: {exc}; reason: {reason}"
                stats.failed += 1
        elif self._already_landed(source, sha256):
            record.status = "skipped_duplicate"
            stats.skipped += 1
        else:
            object_path = f"landing/{source}/{day}/{name}"
            record.object_path = object_path
            try:
                object_uri = self.sink.put(object_path, artifact.body, artifact.content_type, metadata)
                record.status = "landed"
                stats.landed += 1
            except SinkError as exc:
                record.status, record.error = "failed", str(exc)
                stats.failed += 1
        record.object_uri = object_uri

        # Captured before commit: a failed flush expires the ORM instance.
        final_status = record.status
        error_text = record.error
        try:
            self._commit_record(record)
        except IntegrityError as exc:
            if final_status != "landed" or not _is_unique_conflict(exc):
                raise
            # Concurrent run landed the same content first.
            stats.landed -= 1
            stats.skipped += 1
            final_status = "skipped_duplicate"
            self._commit_record(
                _file_record(
                    run, source, artifact, sha256, final_status, object_path, object_uri, error_text
                )
            )
        log.info("%s %s -> %s %s", source, artifact.filename, final_status, object_path or "")

    def _commit_record(self, record: FileRecord) -> None:
        with self.session_factory() as session:
            session.add(record)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                raise

    def _record_fetch_failures(self, run: OpenRun, ctx: FetchContext, stats: RunStats) -> None:
        if not ctx.fetch_errors:
            return
        with self.session_factory() as session:
            for failure in ctx.fetch_errors:
                log.warning("%s fetch failed for %s: %s", run.source, failure.url, failure.error)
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
        stats.fetch_failed += len(ctx.fetch_errors)

    def _already_landed(self, source: str, sha256: str) -> bool:
        with self.session_factory() as session:
            return session.scalar(
                select(FileRecord.id).where(
                    FileRecord.source == source,
                    FileRecord.sha256 == sha256,
                    FileRecord.status == "landed",
                )
            ) is not None

    @staticmethod
    def _unique_name(name: str, used: set[str]) -> str:
        candidate, n = name, 1
        while candidate in used:
            path = PurePosixPath(name)
            candidate = f"{path.stem}_{n}{path.suffix}"
            n += 1
        used.add(candidate)
        return candidate

    def _finish_run(
        self,
        run: OpenRun,
        stats: RunStats,
        error: str | None,
        new_cursor: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if error:
            status = "failed"
        elif stats.failed or stats.fetch_failed or stats.quarantined:
            status = "partial"
        else:
            status = "success"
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
            # Failed sink writes must be retried, so they block the watermark. Fetch failures don't:
            # their URLs never enter new_cursor, so the next run requests them again anyway.
            if error is None and stats.failed == 0:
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


def _metadata(source: str, run_id: str, sha256: str, artifact: RawArtifact) -> dict[str, str]:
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


def _file_record(
    run: OpenRun,
    source: str,
    artifact: RawArtifact,
    sha256: str,
    status: str,
    object_path: str | None,
    object_uri: str | None,
    error: str | None,
) -> FileRecord:
    return FileRecord(
        run_id=run.id,
        source=source,
        dataset=artifact.dataset,
        sha256=sha256,
        size_bytes=len(artifact.body),
        content_type=artifact.content_type,
        original_filename=artifact.filename,
        source_url=artifact.source_url,
        status=status,
        object_path=object_path,
        object_uri=object_uri,
        error=error,
    )
