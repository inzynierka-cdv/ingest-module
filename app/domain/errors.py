class IngestError(Exception):
    """Rejected ingest request (unknown source, disabled source, run already in progress)."""


class SourceNotFound(IngestError):
    pass


class SourceUnavailable(IngestError):
    pass


class RunInProgress(IngestError):
    pass


class DuplicateContent(Exception):
    """Another landed row already holds this source and content hash."""
