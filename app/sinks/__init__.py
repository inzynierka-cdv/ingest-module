from app.config import Settings
from app.sinks.base import Sink, SinkError
from app.sinks.http import HttpSink
from app.sinks.local import LocalSink


def build_sink(settings: Settings) -> Sink:
    if settings.sink == "http":
        return HttpSink(settings.landing_base_url, settings.landing_auth_token)
    return LocalSink(settings.local_sink_dir)


__all__ = ["Sink", "SinkError", "HttpSink", "LocalSink", "build_sink"]
