from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator, Protocol

from app.contracts import SourceContract
from app.http_client import HttpFetcher


@dataclass
class RawArtifact:
    body: bytes
    filename: str
    format: str
    content_type: str
    source_url: str | None = None
    dataset: str | None = None
    meta: dict[str, str] = field(default_factory=dict)


@dataclass
class FetchContext:
    contract: SourceContract
    http: HttpFetcher
    since: datetime | None
    # Cursor persisted by the previous successful run (read-only for connectors).
    cursor: dict[str, Any]
    # Cursor to persist if this run succeeds; connectors rebuild it from what they saw.
    new_cursor: dict[str, Any] = field(default_factory=dict)
    not_modified: list[str] = field(default_factory=list)
    # Per-item download failures that should not abort the rest of the run.
    fetch_errors: list["FetchFailure"] = field(default_factory=list)


@dataclass
class FetchFailure:
    url: str
    filename: str
    error: str
    dataset: str | None = None


class Connector(Protocol):
    def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]: ...
