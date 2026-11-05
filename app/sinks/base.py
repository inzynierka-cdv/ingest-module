from typing import Protocol


class SinkError(Exception):
    pass


class Sink(Protocol):
    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        """Store body under path (e.g. landing/xlsx/2026-11-05/file.xlsx) and return its URI."""
        ...
