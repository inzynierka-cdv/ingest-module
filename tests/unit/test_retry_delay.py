from app.http_client import retry_delay


def test_delay_doubles_each_attempt():
    assert retry_delay(0, None, base_s=2) == 2
    assert retry_delay(1, None, base_s=2) == 4
    assert retry_delay(2, None, base_s=2) == 8


def test_numeric_retry_after_raises_the_floor():
    assert retry_delay(0, "10", base_s=2) == 10
    assert retry_delay(3, "5", base_s=2) == 16


def test_non_numeric_retry_after_is_ignored():
    assert retry_delay(0, "a moment", base_s=2) == 2
    assert retry_delay(1, None, base_s=0) == 0
