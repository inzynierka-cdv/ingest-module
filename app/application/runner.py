import hashlib
import json
import logging
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable

from app.application.ports import Connector, FetchSession, RunStore, Sink, SinkError
from app.config import Settings
from app.domain.artifacts import FetchContext, RawArtifact
from app.domain.contracts import SourceContract
from app.domain.errors import DuplicateContent, IngestError, SourceNotFound, SourceUnavailable
from app.domain.filenames import FORMAT_CONTENT_TYPES, detect_format
from app.domain.layout import (
    LANDING,
    QUARANTINE,
    artifact_metadata,
    forget_http_validator,
    object_path,
    stored_filename,
)
from app.domain.runs import (
    OpenRun,
    RunStats,
    StoredFile,
    resolve_batch_status,
    resolve_run_status,
    should_advance_watermark,
)
from app.domain.validation import validate_artifact

log = logging.getLogger(__name__)

ConnectorFactory = Callable[[], Connector]
FetcherFactory = Callable[[SourceContract], FetchSession]


class IngestRunner:
    def __init__(
        self,
        settings: Settings,
        store: RunStore,
        sink: Sink,
        contracts: dict[str, SourceContract],
        fetcher_factory: FetcherFactory,
        connectors: dict[str, ConnectorFactory],
    ):
        self.settings = settings
        self.store = store
        self.sink = sink
        self.contracts = contracts
        self.fetcher_factory = fetcher_factory
        self.connectors = connectors

    def close(self) -> None:
        self.store.close()
        close = getattr(self.sink, "close", None)
        if callable(close):
            close()

    def contract(self, source: str) -> SourceContract:
        found = self.contracts.get(source)
        if found is None:
            raise SourceNotFound(source)
        return found

    def pullable(self, source: str) -> tuple[SourceContract, ConnectorFactory]:
        """The source's contract and connector, or why it cannot be pulled."""
        contract = self.contract(source)
        if not contract.enabled:
            raise SourceUnavailable(f"source {source!r} is disabled")
        if not contract.connector:
            raise SourceUnavailable(f"source {source!r} is push-only (no connector)")
        connector_cls = self.connectors.get(contract.connector)
        if connector_cls is None:
            raise SourceUnavailable(f"unknown connector {contract.connector!r}")
        return contract, connector_cls

    def pull(self, source: str, trigger: str = "manual") -> dict[str, Any]:
        contract, connector_cls = self.pullable(source)
        run = self.store.start_run(source, trigger)
        stats = RunStats()
        used_names: set[str] = set()
        error: str | None = None
        ctx: FetchContext | None = None
        try:
            since, cursor = self.store.load_watermark(source)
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

    def pull_all(self, trigger: str = "manual") -> dict[str, Any]:
        """Pull every enabled source that has a connector."""
        return self.pull_many(None, trigger)

    def pull_many(self, sources: list[str] | None, trigger: str = "manual") -> dict[str, Any]:
        """Pull the named sources one after another, or every pullable one when sources is None.

        Named sources are checked before any run starts, so a typo fails the request instead of half of it.
        Once runs start, one locked or failed source does not stop the others.
        """
        if sources is None:
            names = [name for name in self.contracts if self._is_pullable(name)]
        else:
            names = list(dict.fromkeys(sources))
            for name in names:
                self.pullable(name)
        results: list[dict[str, Any]] = []
        for name in names:
            try:
                results.append(self.pull(name, trigger))
            except IngestError as exc:
                results.append({"source": name, "status": "failed", "error": str(exc)})
        return {
            "status": resolve_batch_status([item["status"] for item in results]),
            "sink": self.settings.sink,
            "sources": results,
        }

    def _is_pullable(self, source: str) -> bool:
        try:
            self.pullable(source)
        except IngestError:
            return False
        return True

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
        run = self.store.start_run(source, "webhook", allow_concurrent=True)
        stats = RunStats()
        error: str | None = None
        try:
            self._handle_artifact(run, contract, artifact, stats, set(), None)
        except Exception as exc:  # noqa: BLE001 - a push must always close the run log
            log.exception("push %s failed", source)
            error = f"{type(exc).__name__}: {exc}"
        return self._finish_run(run, stats, error, new_cursor=None)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self.store.get_run(run_id)

    def list_runs(self, source: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_runs(source, limit)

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
        name = stored_filename(run.started_at, artifact.filename, used_names)
        day = f"{run.started_at:%Y-%m-%d}"
        metadata = artifact_metadata(source, run.id, sha256, artifact)
        path: str | None = None
        object_uri: str | None = None
        status: str
        error: str | None = None

        reason = validate_artifact(artifact, contract)
        if reason:
            # Challenge pages / truncated files often still send ETags; drop them so the next
            # run retries the real object instead of treating the bad response as current.
            forget_http_validator(new_cursor, artifact.source_url)
            path = object_path(QUARANTINE, source, day, name)
            report = {
                **metadata,
                "reason": reason,
                "quarantined_at": _now_iso(),
                "content_type": artifact.content_type,
                "size_bytes": len(artifact.body),
            }
            try:
                object_uri = self.sink.put(
                    path,
                    artifact.body,
                    artifact.content_type,
                    {**metadata, "quarantine_reason": reason},
                )
                self.sink.put(
                    path + ".error.json",
                    json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"),
                    "application/json",
                    {"source": source, "run_id": run.id},
                )
                status, error = "quarantined", reason
                stats.quarantined += 1
            except SinkError as exc:
                status, error = "failed", f"quarantine write failed: {exc}; reason: {reason}"
                stats.failed += 1
        elif self._already_landed(contract, sha256, artifact.source_url):
            status = "skipped_duplicate"
            stats.skipped += 1
        else:
            path = object_path(LANDING, source, day, name)
            # Under content_and_url the same bytes from another URL land again, as a copy: the registry keeps one
            # "landed" row per content
            copy = contract.dedupe == "content_and_url" and self.store.already_landed(source, sha256)
            try:
                object_uri = self.sink.put(path, artifact.body, artifact.content_type, metadata)
                status = "landed_copy" if copy else "landed"
                stats.landed += 1
            except SinkError as exc:
                status, error = "failed", str(exc)
                stats.failed += 1

        draft = StoredFile(
            run_id=run.id,
            source=source,
            dataset=artifact.dataset,
            sha256=sha256,
            size_bytes=len(artifact.body),
            content_type=artifact.content_type,
            original_filename=artifact.filename,
            source_url=artifact.source_url,
            status=status,
            object_path=path,
            object_uri=object_uri,
            error=error,
        )
        try:
            self.store.save_file(draft)
        except DuplicateContent:
            if status != "landed":
                raise
            # Concurrent run landed the same content first.
            stats.landed -= 1
            stats.skipped += 1
            self.store.save_file(replace(draft, status="skipped_duplicate"))
            status = "skipped_duplicate"
        log.info("%s %s -> %s %s", source, artifact.filename, status, path or "")

    def _record_fetch_failures(self, run: OpenRun, ctx: FetchContext, stats: RunStats) -> None:
        if not ctx.fetch_errors:
            return
        for failure in ctx.fetch_errors:
            log.warning("%s fetch failed for %s: %s", run.source, failure.url, failure.error)
        self.store.save_fetch_failures(run, ctx.fetch_errors)
        stats.fetch_failed += len(ctx.fetch_errors)

    def _already_landed(self, contract: SourceContract, sha256: str, source_url: str | None) -> bool:
        if contract.dedupe == "content_and_url" and source_url:
            return self.store.already_landed(contract.name, sha256, source_url)
        return self.store.already_landed(contract.name, sha256)

    def _finish_run(
        self,
        run: OpenRun,
        stats: RunStats,
        error: str | None,
        new_cursor: dict[str, Any] | None,
    ) -> dict[str, Any]:
        result = self.store.complete_run(
            run,
            stats,
            error,
            new_cursor,
            status=resolve_run_status(stats, error),
            advance_watermark=should_advance_watermark(error, stats.failed),
        )
        _log_run_summary(result)
        return result


def _log_run_summary(run: dict[str, Any]) -> None:
    """One line per finished run: what ends up in ingest_runs, readable in the container logs (Cloud Logging).

    ingest_runs lives in SQLite on the VM, so this line is the only place the run history can be searched from
    outside. Anything but success is a warning; the error is flattened to one line so the entry stays whole.
    """
    message = (
        "run %s source=%s trigger=%s status=%s landed=%d skipped=%d not_modified=%d quarantined=%d failed=%d"
        % (
            run["id"],
            run["source"],
            run["trigger"],
            run["status"],
            run["files_landed"],
            run["files_skipped"],
            run["files_not_modified"],
            run["files_quarantined"],
            run["files_failed"],
        )
    )
    if run["error"]:
        message += " error=" + " ".join(str(run["error"]).split())[:500]
    log.log(logging.INFO if run["status"] == "success" else logging.WARNING, "%s", message)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
