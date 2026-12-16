import re
import unicodedata
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

_EXT_FORMATS = {
    ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv", ".json": "json", ".xml": "xml",
    ".html": "html", ".htm": "html", ".pdf": "pdf", ".docx": "docx",
}
_CONTENT_TYPE_FORMATS = (
    ("spreadsheetml", "xlsx"),
    ("wordprocessingml", "docx"),
    ("ms-excel", "xls"),
    ("text/csv", "csv"),
    ("json", "json"),
    ("xml", "xml"),
    ("text/html", "html"),
    ("application/pdf", "pdf"),
)
FORMAT_CONTENT_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
    "json": "application/json",
    "xml": "application/xml",
    "html": "text/html; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "bin": "application/octet-stream",
}


def content_type_from_headers(headers: Any, fmt: str) -> str:
    value = headers.get("content-type")
    if value is None:
        return FORMAT_CONTENT_TYPES[fmt]
    return value


def detect_format(filename: str | None = None, content_type: str | None = None) -> str:
    if filename:
        fmt = _EXT_FORMATS.get(PurePosixPath(filename.lower()).suffix)
        if fmt:
            return fmt
    ct = (content_type or "").lower()
    for needle, fmt in _CONTENT_TYPE_FORMATS:
        if needle in ct:
            return fmt
    return "bin"


def filename_from_url(url: str) -> str:
    return unquote(PurePosixPath(urlparse(url).path).name) or "download"


def safe_filename(name: str, max_len: int = 150) -> str:
    name = name.replace("ł", "l").replace("Ł", "L")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"
    if len(name) > max_len:
        suffix = PurePosixPath(name).suffix[:10]
        name = name[: max_len - len(suffix)] + suffix
    return name
