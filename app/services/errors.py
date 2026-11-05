class IngestError(Exception):
    """Rejected ingest request (unknown source, disabled source, run already in progress)."""


class SourceNotFound(IngestError):
    pass


class SourceUnavailable(IngestError):
    pass


class RunInProgress(IngestError):
    pass
