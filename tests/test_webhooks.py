from app.services.webhooks import sign, verify_signature

SECRET = "s3cret"
BODY = b'{"hello":"world"}'


def test_roundtrip():
    header = sign(SECRET, BODY)
    assert header.startswith("sha256=")
    assert verify_signature(SECRET, BODY, header)


def test_wrong_secret():
    assert not verify_signature("other", BODY, sign(SECRET, BODY))


def test_wrong_body():
    assert not verify_signature(SECRET, b"tampered", sign(SECRET, BODY))


def test_missing_header():
    assert not verify_signature(SECRET, BODY, None)
    assert not verify_signature(SECRET, BODY, "")
