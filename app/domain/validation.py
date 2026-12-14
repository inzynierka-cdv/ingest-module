import io
import json
import zipfile

from app.domain.artifacts import RawArtifact
from app.domain.contracts import SourceContract

XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0"
PDF_MAGIC = b"%PDF"
ZIP_MAGIC = b"PK\x03\x04"


def is_docx(body: bytes) -> bool:
    """A Word document: a ZIP whose list of members has word/document.xml. Reads the list, not the members."""
    if not body.startswith(ZIP_MAGIC):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            return "word/document.xml" in archive.namelist()
    except (zipfile.BadZipFile, ValueError):
        return False


def sniff_document(body: bytes) -> str | None:
    """pdf or docx by the bytes themselves, whatever the server's Content-Type says; None for anything else."""
    if body.startswith(PDF_MAGIC):
        return "pdf"
    if is_docx(body):
        return "docx"
    return None

# Bot-protection / challenge pages served with HTTP 200 instead of the real content.
DEFAULT_BLOCKED_MARKERS = (
    "_Incapsula_Resource",
    "Request unsuccessful. Incapsula incident",
    "cf-browser-verification",
    "cf-challenge",
    "Attention Required! | Cloudflare",
    "<title>Just a moment...</title>",
)


def validate_artifact(artifact: RawArtifact, contract: SourceContract) -> str | None:
    """Sanity checks only (no parsing of business content). Returns an error message or None."""
    body = artifact.body
    if not body:
        return "empty body"
    if len(body) > contract.max_bytes:
        return f"body has {len(body)} bytes, limit is {contract.max_bytes}"
    if artifact.format not in contract.expected_formats:
        return f"format {artifact.format!r} not in expected_formats {contract.expected_formats}"

    fmt = artifact.format
    if fmt == "xlsx" and not body.startswith(XLSX_MAGIC):
        return "xlsx body does not start with ZIP signature (got HTML error page or truncated file?)"
    if fmt == "xls" and not body.startswith(XLS_MAGIC):
        return "xls body does not start with OLE2 signature"
    if fmt == "pdf" and not body.startswith(PDF_MAGIC):
        return "pdf body does not start with %PDF"
    if fmt == "docx" and not is_docx(body):
        return "docx body is not a ZIP with word/document.xml"
    if fmt == "json":
        try:
            json.loads(body)
        except ValueError as exc:
            return f"invalid json: {exc}"
    if fmt == "html":
        head = body[:200_000].decode("utf-8", errors="replace")
        for marker in (*DEFAULT_BLOCKED_MARKERS, *contract.blocked_markers):
            if marker in head:
                return f"blocked/challenge page detected (marker {marker!r})"
    return None
