from google.api_core.exceptions import GoogleAPIError
from google.cloud import storage

from app.sinks.base import SinkError


class GcsSink:
    """Writes objects to the landing bucket; metadata goes to the object's custom metadata."""

    def __init__(self, bucket_name: str, client: storage.Client | None = None):
        # On the VM credentials and project come from the instance's service account (metadata server)
        self._bucket = (client or storage.Client()).bucket(bucket_name)

    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        blob = self._bucket.blob(path)
        blob.metadata = metadata
        try:
            # if_generation_match=0: create only, never overwrite - the landing zone is append-only
            blob.upload_from_string(body, content_type=content_type, if_generation_match=0)
        except GoogleAPIError as exc:
            raise SinkError(f"upload gs://{self._bucket.name}/{path} failed: {exc}") from exc
        return f"gs://{self._bucket.name}/{path}"
