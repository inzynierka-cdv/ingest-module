from app.sinks.landing import PLACEHOLDER_HOST, build_landing_request, landing_target_ready


def test_request_carries_body_url_and_ingest_headers():
    request = build_landing_request(
        "https://bucket.example",
        "landing/xlsx/2026-11-05/file.xlsx",
        b"PK\x03\x04",
        "application/octet-stream",
        {"sha256": "abc", "original_filename": "Nabór.xlsx", "source_url": "https://src.example/a.xlsx"},
        auth_token="t0ken",
    )
    assert request.method == "PUT"
    assert request.url == "https://bucket.example/landing/xlsx/2026-11-05/file.xlsx"
    assert request.body == b"PK\x03\x04"
    assert request.headers["Content-Type"] == "application/octet-stream"
    assert request.headers["X-Ingest-Sha256"] == "abc"
    assert request.headers["X-Ingest-Source-Url"] == "https://src.example/a.xlsx"
    assert request.headers["X-Ingest-Original-Filename"].startswith("Nab")
    assert request.headers["Authorization"] == "Bearer t0ken"


def test_placeholder_or_flag_off_is_not_ready_to_send():
    placeholder = f"https://{PLACEHOLDER_HOST}/landing"
    assert landing_target_ready(placeholder, dispatch=True) is False
    assert landing_target_ready("https://bucket.example", dispatch=False) is False
    assert landing_target_ready("https://bucket.example", dispatch=True) is True
