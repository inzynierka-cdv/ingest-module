import json
from pathlib import Path

from app.sinks.base import SinkError


class LocalSink:
    """Writes objects to a local directory, with metadata in a <file>.meta.json sidecar."""

    def __init__(self, root: Path):
        self.root = root.resolve()

    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        target = (self.root / path).resolve()
        if self.root not in target.parents:
            raise SinkError(f"path escapes sink root: {path}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            sidecar = target.with_name(target.name + ".meta.json")
            sidecar.write_text(
                json.dumps({"content_type": content_type, **metadata}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            raise SinkError(f"write {target} failed: {exc}") from exc
        return target.as_uri()
