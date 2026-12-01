from app.domain.runs import RunStats, resolve_batch_status, resolve_run_status, should_advance_watermark


def test_connector_error_fails_the_run_even_when_files_landed():
    stats = RunStats(landed=2)
    assert resolve_run_status(stats, "RuntimeError: upstream down") == "failed"


def test_quarantine_fetch_or_sink_failure_is_partial():
    assert resolve_run_status(RunStats(quarantined=1), None) == "partial"
    assert resolve_run_status(RunStats(fetch_failed=1), None) == "partial"
    assert resolve_run_status(RunStats(failed=1), None) == "partial"


def test_batch_fails_when_any_source_failed():
    assert resolve_batch_status(["success", "failed"]) == "failed"
    assert resolve_batch_status(["partial", "failed"]) == "failed"
    assert resolve_batch_status(["success", "partial"]) == "partial"
    assert resolve_batch_status(["success", "success"]) == "success"
    assert resolve_batch_status([]) == "success"


def test_clean_run_is_success():
    assert resolve_run_status(RunStats(landed=3, skipped=1, not_modified=2), None) == "success"


def test_watermark_advances_unless_the_run_or_a_sink_write_failed():
    assert should_advance_watermark(None, sink_failures=0) is True
    assert should_advance_watermark("RuntimeError: boom", sink_failures=0) is False
    assert should_advance_watermark(None, sink_failures=1) is False


def test_fetch_failures_do_not_block_the_watermark():
    # Their URLs never enter the cursor, so the next run requests them again.
    stats = RunStats(fetch_failed=2, quarantined=1)
    assert resolve_run_status(stats, None) == "partial"
    assert should_advance_watermark(None, stats.failed) is True
