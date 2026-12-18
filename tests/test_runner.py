import logging
from typing import Iterator

import httpx
import pytest
import respx
from sqlalchemy import select

from app.connectors.base import FetchContext, RawArtifact
from app.db.models import FileRecord, SourceWatermark
from app.domain.errors import RunInProgress, SourceUnavailable
from tests.conftest import XLSX_BYTES, fixture_text, make_runner


def _xlsx_mocks() -> None:
    respx.get("https://www.funduszeunijne.gov.pl/aktualne-nabory").mock(
        return_value=httpx.Response(200, text=fixture_text("xlsx_index.html"))
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES, headers={"ETag": '"k1"'})
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg", headers={"ETag": '"r1"'})
    )


@respx.mock
def test_pull_lands_raw_files_and_records_run(runner, settings):
    _xlsx_mocks()
    result = runner.pull("xlsx", "manual")
    assert result["status"] == "success"
    assert result["files_landed"] == 3  # index html + 2 xlsx
    assert result["files_skipped"] == 0
    landed = [f for f in result["files"] if f["status"] == "landed"]
    paths = {f["object_path"] for f in landed}
    assert any(p.startswith("landing/xlsx/") and p.endswith(".html") for p in paths)
    assert any(p.endswith("NABORY_Krajowe.xlsx") for p in paths)
    sink_root = settings.local_sink_dir
    for f in landed:
        assert (sink_root / f["object_path"]).is_file()


@respx.mock
def test_second_pull_skips_duplicate_hashes(runner):
    _xlsx_mocks()
    first = runner.pull("xlsx")
    second = runner.pull("xlsx")
    assert first["status"] == "success"
    assert second["status"] == "success"
    assert second["files_landed"] == 0
    assert second["files_skipped"] == 3
    assert {f["status"] for f in second["files"]} == {"skipped_duplicate"}


@respx.mock
def test_unique_conflict_counts_as_skip(runner, monkeypatch):
    _xlsx_mocks()
    first = runner.pull("xlsx")
    assert first["files_landed"] == 3
    monkeypatch.setattr(runner, "_already_landed", lambda _contract, _sha, _url: False)
    second = runner.pull("xlsx")
    assert second["status"] == "success"
    assert second["files_landed"] == 0
    assert second["files_skipped"] == 3
    assert {f["status"] for f in second["files"]} == {"skipped_duplicate"}


@respx.mock
def test_not_modified_xlsx_is_counted(runner):
    _xlsx_mocks()
    runner.pull("xlsx")
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(304)
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(304)
    )
    result = runner.pull("xlsx")
    assert result["files_not_modified"] == 2
    # index HTML is identical → skipped_duplicate
    assert result["files_skipped"] == 1
    assert result["files_landed"] == 0


@respx.mock
def test_quarantine_writes_error_sidecar_and_drops_etag(runner, settings):
    respx.get("https://www.funduszeunijne.gov.pl/aktualne-nabory").mock(
        return_value=httpx.Response(200, text=fixture_text("xlsx_index.html"))
    )
    challenge = fixture_text("incapsula.html").encode("utf-8")
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(200, content=challenge, headers={"ETag": '"bad"'})
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg", headers={"ETag": '"r1"'})
    )
    result = runner.pull("xlsx")
    assert result["status"] == "partial"
    assert result["files_quarantined"] == 1
    q = next(f for f in result["files"] if f["status"] == "quarantined")
    assert q["object_path"].startswith("quarantine/xlsx/")
    assert (settings.local_sink_dir / q["object_path"]).is_file()
    assert (settings.local_sink_dir / (q["object_path"] + ".error.json")).is_file()

    with runner.store.session_factory() as session:
        watermark = session.get(SourceWatermark, "xlsx")
        http_cursor = (watermark.cursor or {}).get("http", {})
    assert "https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx" not in http_cursor
    assert "https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx" in http_cursor


@respx.mock
def test_fetch_failed_does_not_abort_other_files(runner):
    respx.get("https://www.funduszeunijne.gov.pl/aktualne-nabory").mock(
        return_value=httpx.Response(200, text=fixture_text("xlsx_index.html"))
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(404, text="missing")
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg")
    )
    result = runner.pull("xlsx")
    assert result["status"] == "partial"
    assert result["files_failed"] == 1
    assert result["files_landed"] == 2  # index + regional
    assert any(f["status"] == "fetch_failed" for f in result["files"])


def _summary_records(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "app.application.runner" and r.getMessage().startswith("run ")]


@respx.mock
def test_finished_run_logs_one_summary_line(runner, caplog):
    _xlsx_mocks()
    with caplog.at_level(logging.INFO, logger="app.application.runner"):
        result = runner.pull("xlsx", "schedule")
    (record,) = _summary_records(caplog)
    assert record.levelno == logging.INFO
    assert record.getMessage() == (
        f"run {result['id']} source=xlsx trigger=schedule status=success "
        "landed=3 skipped=0 not_modified=0 quarantined=0 failed=0"
    )


@respx.mock
def test_partial_run_summary_is_a_warning_with_counts(runner, caplog):
    respx.get("https://www.funduszeunijne.gov.pl/aktualne-nabory").mock(
        return_value=httpx.Response(200, text=fixture_text("xlsx_index.html"))
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/1/NABORY_Krajowe.xlsx").mock(
        return_value=httpx.Response(404, text="missing")
    )
    respx.get("https://www.funduszeunijne.gov.pl/media/2/NABORY_Regionalne.xlsx").mock(
        return_value=httpx.Response(200, content=XLSX_BYTES + b"reg")
    )
    with caplog.at_level(logging.INFO, logger="app.application.runner"):
        runner.pull("xlsx")
    (record,) = _summary_records(caplog)
    assert record.levelno == logging.WARNING
    assert "status=partial landed=2 skipped=0 not_modified=0 quarantined=0 failed=1" in record.getMessage()


def test_failed_run_summary_carries_the_error_on_one_line(settings, caplog):
    class BrokenConnector:
        def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
            raise RuntimeError("boom\nsecond line")
            yield  # pragma: no cover - makes this a generator

    runner = make_runner(settings, connectors={"mfipr_xlsx": BrokenConnector})
    with caplog.at_level(logging.INFO, logger="app.application.runner"):
        runner.pull("xlsx")
    (record,) = _summary_records(caplog)
    assert record.levelno == logging.WARNING
    message = record.getMessage()
    assert "status=failed" in message
    assert message.endswith("error=RuntimeError: boom second line")
    assert "\n" not in message


def test_disabled_and_push_only_sources(runner):
    with pytest.raises(SourceUnavailable, match="disabled"):
        runner.pull("example_push")
    runner.contracts["xlsx"] = runner.contracts["xlsx"].model_copy(update={"enabled": False})
    with pytest.raises(SourceUnavailable, match="disabled"):
        runner.pull("xlsx")


def test_concurrent_run_lock(settings):
    class BlockingConnector:
        def fetch(self, ctx: FetchContext) -> Iterator[RawArtifact]:
            raise RuntimeError("should not be called")

    runner = make_runner(settings, connectors={"mfipr_xlsx": BlockingConnector})
    with runner.store.session_factory() as session:
        from app.db.models import IngestRun, utcnow
        session.add(IngestRun(id="lock-1", source="xlsx", trigger="schedule", status="running", started_at=utcnow()))
        session.commit()
    with pytest.raises(RunInProgress):
        runner.pull("xlsx")


def test_webhook_push_lands_payload(runner):
    contract = runner.contracts["example_push"].model_copy(update={"enabled": True})
    runner.contracts["example_push"] = contract
    body = b'{"nabor":1}'
    result = runner.push("example_push", body, "application/json", "payload.json")
    assert result["status"] == "success"
    assert result["files_landed"] == 1
    assert result["files"][0]["object_path"].startswith("landing/example_push/")


@respx.mock
def test_same_bytes_from_a_new_url_land_as_a_copy_when_the_contract_asks(runner, tmp_path, monkeypatch):
    # Institutions upload one criteria PDF once per call; the loader must learn that each URL serves it
    from app.config import get_settings

    urls = ["https://a.test/media/1/kryteria.pdf", "https://a.test/media/2/kryteria.pdf"]
    targets = tmp_path / "documents.json"
    targets.write_text('{"urls": ["%s", "%s"]}' % tuple(urls), encoding="utf-8")
    monkeypatch.setenv("CALL_DOCUMENT_TARGETS", str(targets))
    get_settings.cache_clear()
    for url in urls:
        respx.get(url).mock(return_value=httpx.Response(200, content=b"%PDF-1.7 same bytes"))
    respx.get("https://a.test/robots.txt").mock(return_value=httpx.Response(404))
    contract = runner.contracts["call_document"]
    try:
        first = runner.pull("call_document")
        # Fetched again (no longer fresh): the same bytes from the same URLs are plain duplicates
        runner.contracts["call_document"] = contract.model_copy(update={"params": {**contract.params, "refetch_days": 0}})
        second = runner.pull("call_document")
    finally:
        get_settings.cache_clear()

    assert [(f["source_url"], f["status"]) for f in first["files"]] == [
        (urls[0], "landed"),
        (urls[1], "landed_copy"),
    ]
    assert first["files_landed"] == 2
    assert {f["status"] for f in second["files"]} == {"skipped_duplicate"}


def test_landed_unique_index_on_source_hash(runner):
    from sqlalchemy.exc import IntegrityError

    from app.db.models import IngestRun, utcnow

    with runner.store.session_factory() as session:
        session.add(IngestRun(id="run-a", source="xlsx", trigger="manual", status="success", started_at=utcnow()))
        session.commit()
        session.add(FileRecord(
            run_id="run-a", source="xlsx", status="landed", sha256="aaa",
            size_bytes=1, original_filename="a.xlsx",
        ))
        session.commit()
        session.add(FileRecord(
            run_id="run-a", source="xlsx", status="skipped_duplicate", sha256="aaa",
            size_bytes=1, original_filename="a.xlsx",
        ))
        session.commit()
        with pytest.raises(IntegrityError):
            session.add(FileRecord(
                run_id="run-a", source="xlsx", status="landed", sha256="aaa",
                size_bytes=1, original_filename="a.xlsx",
            ))
            session.commit()
        session.rollback()
        rows = session.scalars(select(FileRecord).where(FileRecord.sha256 == "aaa")).all()
        assert len(rows) == 2
