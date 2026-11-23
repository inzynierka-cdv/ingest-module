from datetime import date, datetime, timezone

from app.connectors.bzp import bzp_has_more, publication_window
from app.connectors.sedia import sedia_has_more
from app.connectors.ted import ted_next_token


def test_publication_window_uses_lookback_then_watermark():
    today = date(2026, 11, 14)
    assert publication_window(None, 3, today) == ("2026-11-11", "2026-11-14")
    since = datetime(2026, 11, 13, 6, 0, tzinfo=timezone.utc)
    assert publication_window(since, 3, today) == ("2026-11-13", "2026-11-14")
    future = datetime(2026, 11, 20, tzinfo=timezone.utc)
    assert publication_window(future, 3, today) == ("2026-11-14", "2026-11-14")


def test_page_helpers_stop_on_a_short_page():
    assert bzp_has_more([{"id": 1}], 1) is True
    assert bzp_has_more([], 1) is False
    assert sedia_has_more({"results": [{}], "totalResults": 2}, page=1, page_size=1) is True
    assert sedia_has_more({"results": [{}], "totalResults": 2}, page=2, page_size=1) is False
    assert ted_next_token({"notices": [{}], "iterationNextToken": "abc"}, limit=1) == "abc"
    assert ted_next_token({"notices": [], "iterationNextToken": "abc"}, limit=1) is None
