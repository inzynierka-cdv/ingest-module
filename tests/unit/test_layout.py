from datetime import datetime, timezone

from app.domain.artifacts import RawArtifact
from app.domain.layout import (
    LANDING,
    QUARANTINE,
    artifact_metadata,
    forget_http_validator,
    object_path,
    stored_filename,
    unique_name,
)


def test_unique_name_suffixes_collisions_only():
    used: set[str] = set()
    assert unique_name("a.xlsx", used) == "a.xlsx"
    assert unique_name("a.xlsx", used) == "a_1.xlsx"
    assert unique_name("a.xlsx", used) == "a_2.xlsx"
    assert unique_name("b.xlsx", used) == "b.xlsx"


def test_unique_name_ignores_case():
    # Two documents of one run, seen on 2026-12-14: one file on a case-insensitive local disk
    used: set[str] = set()
    assert unique_name("regulamin_wyboru_projektow.docx", used) == "regulamin_wyboru_projektow.docx"
    assert unique_name("Regulamin_wyboru_projektow.docx", used) == "Regulamin_wyboru_projektow_1.docx"


def test_stored_filename_prefixes_utc_timestamp():
    started = datetime(2026, 11, 5, 8, 9, 7, tzinfo=timezone.utc)
    assert stored_filename(started, "Nabór.xlsx", set()) == "20261105T080907Z_Nabor.xlsx"


def test_object_path_zones():
    assert object_path(LANDING, "xlsx", "2026-11-05", "file.xlsx") == "landing/xlsx/2026-11-05/file.xlsx"
    assert object_path(QUARANTINE, "feng", "2026-11-05", "file.xlsx") == "quarantine/feng/2026-11-05/file.xlsx"


def test_metadata_drops_empty_values():
    artifact = RawArtifact(
        body=b"x",
        filename="a.xlsx",
        format="xlsx",
        content_type="application/octet-stream",
        dataset=None,
        source_url="",
        meta={"sheet": "Aktualne", "blank": ""},
    )
    meta = artifact_metadata("xlsx", "run-1", "abc", artifact)
    assert meta["original_filename"] == "a.xlsx"
    assert meta["sheet"] == "Aktualne"
    assert "dataset" not in meta
    assert "source_url" not in meta
    assert "blank" not in meta


def test_forget_http_validator_removes_only_the_bad_url():
    cursor = {"http": {"https://bad": {"etag": "1"}, "https://ok": {"etag": "2"}}}
    forget_http_validator(cursor, "https://bad")
    assert list(cursor["http"]) == ["https://ok"]


def test_forget_http_validator_does_not_invent_an_http_key():
    cursor: dict = {}
    forget_http_validator(cursor, "https://bad")
    forget_http_validator(None, "https://bad")
    forget_http_validator(cursor, None)
    assert cursor == {}
