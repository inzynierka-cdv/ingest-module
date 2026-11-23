from app.domain.filenames import (
    FORMAT_CONTENT_TYPES,
    content_type_from_headers,
    detect_format,
    filename_from_url,
    safe_filename,
)


def test_filename_extension_wins_over_content_type():
    assert detect_format("Nabory.CSV", "application/json") == "csv"


def test_content_type_used_when_extension_is_unknown():
    assert detect_format("notes.txt", "application/json; charset=utf-8") == "json"
    assert detect_format(None, "text/html") == "html"


def test_unknown_payload_is_bin():
    assert detect_format(None, None) == "bin"
    assert detect_format("file.bin", "application/octet-stream") == "bin"


def test_filename_from_url_decodes_and_falls_back():
    assert filename_from_url("https://example.test/a/NABORY%20Krajowe.xlsx?dl=1") == "NABORY Krajowe.xlsx"
    assert filename_from_url("https://example.test/folder/") == "folder"
    assert filename_from_url("https://example.test/") == "download"


def test_safe_filename_strips_polish_letters_and_path_chars():
    assert safe_filename("Łódź nabór.xlsx") == "Lodz_nabor.xlsx"
    assert safe_filename("../a b.xlsx") == "a_b.xlsx"
    assert safe_filename("???") == "file"


def test_safe_filename_keeps_a_short_suffix_when_truncated():
    original = ("a" * 40) + ".xlsx"
    trimmed = safe_filename(original, max_len=12)
    assert len(trimmed) == 12
    assert trimmed.endswith(".xlsx")


def test_missing_content_type_uses_format_default():
    assert content_type_from_headers({}, "html") == FORMAT_CONTENT_TYPES["html"]
    assert content_type_from_headers({"content-type": "text/plain"}, "html") == "text/plain"
