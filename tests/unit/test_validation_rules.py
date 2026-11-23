from app.domain.artifacts import RawArtifact
from app.domain.contracts import SourceContract
from app.domain.validation import PDF_MAGIC, XLS_MAGIC, XLSX_MAGIC, validate_artifact


def _contract(**kwargs) -> SourceContract:
    data = {
        "name": "xlsx",
        "connector": "mfipr_xlsx",
        "expected_formats": ["html", "xlsx", "xls", "pdf", "json"],
        "max_bytes": 1024,
    }
    data.update(kwargs)
    return SourceContract.model_validate(data)


def _artifact(body: bytes, fmt: str) -> RawArtifact:
    return RawArtifact(body=body, filename=f"file.{fmt}", format=fmt, content_type="application/octet-stream")


def test_json_pdf_and_xls_magic():
    assert validate_artifact(_artifact(b'{"ok":1}', "json"), _contract()) is None
    assert validate_artifact(_artifact(PDF_MAGIC + b"-1.4", "pdf"), _contract()) is None
    assert validate_artifact(_artifact(XLS_MAGIC + b"\x00", "xls"), _contract()) is None
    assert validate_artifact(_artifact(XLSX_MAGIC, "xlsx"), _contract()) is None


def test_bad_signatures_and_json_are_named():
    assert "OLE2" in validate_artifact(_artifact(b"not-xls", "xls"), _contract())
    assert "%PDF" in validate_artifact(_artifact(b"nope", "pdf"), _contract())
    assert "invalid json" in validate_artifact(_artifact(b"{", "json"), _contract())


def test_contract_marker_blocks_html_that_default_markers_allow():
    art = _artifact(b"<html>portal-wall</html>", "html")
    assert validate_artifact(art, _contract()) is None
    err = validate_artifact(art, _contract(blocked_markers=["portal-wall"]))
    assert err and "portal-wall" in err


def test_plain_html_page_passes():
    art = _artifact(b"<html><title>Nabory</title></html>", "html")
    assert validate_artifact(art, _contract()) is None
