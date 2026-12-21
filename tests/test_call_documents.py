import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from app.config import get_settings
from app.connectors.call_documents import CallDocumentsConnector, document_filename
from app.contracts import load_contracts
from app.domain.artifacts import RawArtifact
from app.domain.layout import forget_http_validator
from app.domain.validation import is_docx, sniff_document, validate_artifact
from tests.test_connectors import _ctx

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def docx_bytes(members: tuple[str, ...] = ("[Content_Types].xml", "word/document.xml")) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in members:
            archive.writestr(name, "<x/>")
    return buffer.getvalue()


TODAY = datetime.now(timezone.utc).date()


@pytest.fixture
def targets(tmp_path, monkeypatch):
    """Write a target list and point CALL_DOCUMENT_TARGETS at it."""

    def _write(urls: list[str]) -> None:
        path = tmp_path / "documents.json"
        path.write_text(json.dumps({"urls": urls}), encoding="utf-8")
        monkeypatch.setenv("CALL_DOCUMENT_TARGETS", str(path))
        get_settings.cache_clear()

    yield _write
    get_settings.cache_clear()


def contract(settings, **params):
    base = load_contracts(settings.contracts_dir)["call_document"]
    return base.model_copy(update={"params": {**base.params, **params}})


def fetch(settings, cursor=None, **params):
    # robots.txt has its own tests; elsewhere it would be one more route in every test
    params.setdefault("robots", False)
    with httpx.Client() as client:
        ctx = _ctx(contract(settings, **params), client)
        ctx.cursor = cursor or {}
        return list(CallDocumentsConnector().fetch(ctx)), ctx


@respx.mock
def test_documents_land_by_their_bytes_under_the_listed_url(settings, targets):
    pdf_url = "https://www.funduszeunijne.gov.pl/media/1/Regulamin%20naboru.pdf"
    docx_url = "https://funduszeue.wzp.pl/sites/default/files/regulamin"
    targets([pdf_url, docx_url, "https://www.parp.gov.pl/storage/regulamin.pdf"])
    respx.get(pdf_url).mock(
        return_value=httpx.Response(200, content=PDF, headers={"content-type": "application/octet-stream", "etag": "v1"})
    )
    respx.get(docx_url).mock(return_value=httpx.Response(200, content=docx_bytes()))

    artifacts, ctx = fetch(settings)

    # PARP is skipped by the contract; the server's content-type does not decide the format
    assert [(a.source_url, a.filename, a.format, a.content_type, a.dataset) for a in artifacts] == [
        (pdf_url, "Regulamin naboru.pdf", "pdf", "application/pdf", "www.funduszeunijne.gov.pl"),
        (
            docx_url,
            "regulamin.docx",
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "funduszeue.wzp.pl",
        ),
    ]
    assert ctx.new_cursor["fetched"] == {pdf_url: TODAY.isoformat(), docx_url: TODAY.isoformat()}
    assert ctx.new_cursor["http"][pdf_url] == {"etag": "v1"}


@respx.mock
def test_a_document_fetched_lately_is_not_fetched_again(settings, targets):
    recent, old = "https://example.test/recent.pdf", "https://example.test/old.pdf"
    targets([recent, old])
    recent_route = respx.get(recent).mock(return_value=httpx.Response(200, content=PDF))
    old_route = respx.get(old).mock(return_value=httpx.Response(304))
    cursor = {
        "fetched": {recent: (TODAY - timedelta(days=3)).isoformat(), old: (TODAY - timedelta(days=31)).isoformat()},
        "http": {recent: {"etag": "r1"}, old: {"etag": "o1"}},
    }

    artifacts, ctx = fetch(settings, cursor=cursor)

    assert artifacts == []
    assert not recent_route.called
    # Due again: asked conditionally, and unchanged
    assert old_route.calls[0].request.headers["If-None-Match"] == "o1"
    assert ctx.not_modified == [old]
    # What is known about both is carried on
    assert ctx.new_cursor["fetched"] == {recent: cursor["fetched"][recent], old: TODAY.isoformat()}
    assert ctx.new_cursor["http"] == {recent: {"etag": "r1"}, old: {"etag": "o1"}}


@respx.mock
def test_what_is_no_document_is_a_failure_asked_again_only_when_due(settings, targets):
    viewer, gone = "https://example.test/viewer?id=1", "https://example.test/gone.pdf"
    targets([viewer, gone])
    respx.get(viewer).mock(
        return_value=httpx.Response(200, text="<html>viewer</html>", headers={"content-type": "text/html", "etag": "x"})
    )
    respx.get(gone).mock(return_value=httpx.Response(404))

    artifacts, ctx = fetch(settings)

    assert artifacts == []
    assert [(f.url, f.error) for f in ctx.fetch_errors] == [
        (viewer, "not a PDF or DOCX: text/html"),
        (gone, f"GET {gone} -> HTTP 404"),
    ]
    # The viewer answered and waits for its turn; the 404 is tried again by the next run
    assert ctx.new_cursor["fetched"] == {viewer: TODAY.isoformat()}
    assert viewer not in ctx.new_cursor.get("http", {})


@respx.mock
def test_a_document_over_the_limit_is_not_landed(settings, targets):
    url = "https://example.test/big.pdf"
    targets([url])
    respx.get(url).mock(return_value=httpx.Response(200, content=PDF + b"x" * 100))

    with httpx.Client() as client:
        ctx = _ctx(contract(settings, robots=False).model_copy(update={"max_bytes": 50}), client)
        ctx.cursor = {}
        artifacts = list(CallDocumentsConnector().fetch(ctx))

    assert artifacts == []
    assert ctx.fetch_errors[0].error == f"{len(PDF) + 100} bytes, the limit is 50"
    # Asked again when due, not every run
    assert ctx.new_cursor["fetched"] == {url: TODAY.isoformat()}


def test_a_quarantined_document_is_due_again():
    cursor = {"fetched": {"https://a.test/r.pdf": "2026-12-01"}, "http": {"https://a.test/r.pdf": {"etag": "1"}}}
    forget_http_validator(cursor, "https://a.test/r.pdf")
    assert cursor == {"fetched": {}, "http": {}}


def test_sniffing_and_validation(settings):
    assert sniff_document(PDF) == "pdf"
    assert sniff_document(docx_bytes()) == "docx"
    # An XLSX or a ZIP of annexes is a ZIP without word/document.xml
    assert sniff_document(docx_bytes(("xl/workbook.xml",))) is None
    assert sniff_document(b"PK\x03\x04 truncated") is None
    assert sniff_document(b"<html>") is None
    assert is_docx(docx_bytes())

    def check(body: bytes, fmt: str) -> str | None:
        return validate_artifact(RawArtifact(body=body, filename="f", format=fmt, content_type=""), base)

    base = load_contracts(settings.contracts_dir)["call_document"]
    assert check(docx_bytes(), "docx") is None
    assert check(docx_bytes(("xl/workbook.xml",)), "docx") == "docx body is not a ZIP with word/document.xml"


def test_document_filename():
    assert document_filename("https://a.test/files/Regulamin%20naboru.PDF", "pdf") == "Regulamin naboru.PDF"
    assert document_filename("https://a.test/download?id=5", "docx") == "download.docx"
    assert document_filename("https://a.test/", None) == "download"


def test_absent_targets_preserve_document_dates_and_validators(settings, tmp_path, monkeypatch, targets):
    url = "https://a.test/regulamin.pdf"
    cursor = {"http": {url: {"etag": "1"}}, "fetched": {url: TODAY.isoformat()}}
    monkeypatch.setenv("CALL_DOCUMENT_TARGETS", str(tmp_path / "missing.json"))
    get_settings.cache_clear()
    assert fetch(settings, cursor)[1].new_cursor == cursor
    targets([])
    assert not fetch(settings, cursor)[1].new_cursor.get("fetched")


@respx.mock
def test_failures_cannot_keep_later_documents_out_of_a_capped_batch(settings, targets):
    first, last = "https://a.test/404", "https://a.test/doc"
    targets([first, last])
    respx.get(first).mock(return_value=httpx.Response(404))
    respx.get(last).mock(return_value=httpx.Response(304))
    cursor = {"http": {last: {"etag": "1"}}, "fetched": {last: "2020-01-01"}}
    _, failed = fetch(settings, cursor, max_documents=1)
    assert failed.new_cursor["http"] == cursor["http"] and failed.new_cursor["fetched"] == cursor["fetched"]
    _, following = fetch(settings, failed.new_cursor, max_documents=1)
    assert following.not_modified == [last]
