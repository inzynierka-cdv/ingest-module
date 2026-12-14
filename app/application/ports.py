from typing import Any, Iterator, Protocol

from app.domain.artifacts import FetchContext, FetchFailure, RawArtifact
from app.domain.runs import OpenRun, RunStats, StoredFile


class SinkError(Exception):
    pass


class Sink(Protocol):
    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        """Store body under path (e.g. landing/xlsx/2026-11-05/file.xlsx) and return its URI."""
        ...


class FetchSession(Protocol):
    def __enter__(self) -> "FetchSession": ...

    def __exit__(self, *args: object) -> None: ...


class Connector(Protocol):
    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]: ...


class RunStore(Protocol):
    def load_watermark(self, source: str) -> tuple[Any, dict[str, Any]]: ...

    def start_run(self, source: str, trigger: str, *, allow_concurrent: bool = False) -> OpenRun: ...

    def already_landed(self, source: str, sha256: str, source_url: str | None = None) -> bool: ...

    def save_file(self, draft: StoredFile) -> None: ...

    def save_fetch_failures(self, run: OpenRun, failures: list[FetchFailure]) -> None: ...

    def complete_run(
        self,
        run: OpenRun,
        stats: RunStats,
        error: str | None,
        new_cursor: dict[str, Any] | None,
        *,
        status: str,
        advance_watermark: bool,
    ) -> dict[str, Any]: ...

    def get_run(self, run_id: str) -> dict[str, Any] | None: ...

    def list_runs(self, source: str | None, limit: int) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


class SecretSource(Protocol):
    def get(self, name: str) -> str | None: ...
