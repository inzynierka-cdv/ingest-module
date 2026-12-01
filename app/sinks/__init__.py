from app.config import Settings
from app.sinks.base import Sink, SinkError
from app.sinks.gcs import GcsSink
from app.sinks.http import HttpSink
from app.sinks.landing import landing_target_ready
from app.sinks.local import LocalSink
from app.sinks.preparing import PreparingSink


def build_sink(settings: Settings) -> Sink:
    """gcs writes to the landing bucket. Otherwise local files plus a prepared landing PUT."""
    if settings.sink == "gcs":
        if not settings.gcs_bucket:
            raise ValueError("BUCKET_NAME (or GCS_BUCKET) is required when SINK=gcs")
        return GcsSink(settings.gcs_bucket, settings.gcp_project)
    if landing_target_ready(settings.landing_base_url, settings.landing_dispatch) and settings.sink == "http":
        return HttpSink(settings.landing_base_url, settings.landing_auth_token, settings.http_timeout_s)
    return PreparingSink(
        LocalSink(settings.local_sink_dir),
        settings.landing_base_url,
        settings.landing_auth_token,
        dispatch=settings.landing_dispatch,
        timeout_s=settings.http_timeout_s,
    )


__all__ = ["Sink", "SinkError", "GcsSink", "HttpSink", "LocalSink", "PreparingSink", "build_sink"]
