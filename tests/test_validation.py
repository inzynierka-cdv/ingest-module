from app.connectors.base import RawArtifact
from app.contracts import SourceContract
from app.services.validation import validate_artifact
from tests.conftest import XLSX_BYTES, fixture_bytes


def _contract(**kwargs) -> SourceContract:
    data = {"name": "xlsx", "connector": "mfipr_xlsx", "expected_formats": ["html", "xlsx"], "max_bytes": 1024}
    data.update(kwargs)
    return SourceContract.model_validate(data)


def _artifact(body: bytes, fmt: str = "xlsx") -> RawArtifact:
    return RawArtifact(body=body, filename=f"file.{fmt}", format=fmt, content_type="application/octet-stream")


def test_xlsx_magic_ok():
    assert validate_artifact(_artifact(XLSX_BYTES), _contract()) is None


def test_empty_body():
    assert validate_artifact(_artifact(b""), _contract()) == "empty body"


def test_too_large():
    assert "limit" in validate_artifact(_artifact(XLSX_BYTES), _contract(max_bytes=4))


def test_xlsx_without_zip_signature():
    err = validate_artifact(_artifact(b"<html>not xlsx</html>"), _contract())
    assert err and "ZIP" in err


def test_unexpected_format():
    art = _artifact(b"{}", "json")
    assert "not in expected_formats" in validate_artifact(art, _contract())


def test_incapsula_html_quarantined():
    art = _artifact(fixture_bytes("incapsula.html"), "html")
    err = validate_artifact(art, _contract())
    assert err and "blocked" in err
