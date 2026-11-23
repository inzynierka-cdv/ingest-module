from typing import Any

from google.api_core import exceptions as gexc
from google.auth import exceptions as auth_exc
from google.cloud import storage

from app.sinks.base import SinkError


class GcsSink:
    """Writes raw objects to a GCS bucket: landing/{source}/{date}/{file} and quarantine/...

    Objects are create-only. ``if_generation_match=0`` makes GCS refuse a write to an
    existing name, which matches the landing zone being append-only and the ingest
    service account holding only ``roles/storage.objectCreator``.
    """

    def __init__(
        self,
        bucket_name: str,
        project: str | None = None,
        timeout_s: float = 120.0,
        client: Any | None = None,
    ):
        self.bucket_name = bucket_name
        self.timeout_s = timeout_s
        self._owns_client = client is None
        self._client = client or storage.Client(project=project)
        # No API call here: objects.create is the only permission this sink needs.
        self._bucket = self._client.bucket(bucket_name)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def put(self, path: str, body: bytes, content_type: str, metadata: dict[str, str]) -> str:
        uri = f"gs://{self.bucket_name}/{path}"
        blob = self._bucket.blob(path)
        blob.metadata = dict(metadata)
        try:
            blob.upload_from_string(
                body,
                content_type=content_type,
                if_generation_match=0,
                timeout=self.timeout_s,
            )
        except gexc.PreconditionFailed as exc:
            raise SinkError(f"{uri} already exists; landing objects are never overwritten") from exc
        except gexc.Forbidden as exc:
            raise SinkError(f"no permission to create {uri}: {exc}") from exc
        except (gexc.GoogleAPICallError, gexc.RetryError, auth_exc.GoogleAuthError, OSError) as exc:
            raise SinkError(f"upload to {uri} failed: {exc}") from exc
        return uri
