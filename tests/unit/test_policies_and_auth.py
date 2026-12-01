from app.api.security import EnvironSecrets, authorization_ok
from app.db.store import is_unique_conflict
from app.domain.webhooks import sign, verify_signature


def test_open_api_when_no_token_is_configured():
    assert authorization_ok(None, None) is True
    assert authorization_ok("Bearer whatever", None) is True


def test_bearer_must_match_exactly():
    assert authorization_ok("Bearer s3cret", "s3cret") is True
    assert authorization_ok("Bearer other", "s3cret") is False
    assert authorization_ok(None, "s3cret") is False
    assert authorization_ok("s3cret", "s3cret") is False


def test_signature_header_whitespace_is_ignored():
    body = b'{"nabor":1}'
    header = "  " + sign("hook", body) + "\n"
    assert verify_signature("hook", body, header) is True
    assert verify_signature("hook", body, "sha256=deadbeef") is False


def test_secrets_read_the_mapping_they_were_given():
    secrets = EnvironSecrets({"WEBHOOK_SECRET_EXAMPLE": "hook"})
    assert secrets.get("WEBHOOK_SECRET_EXAMPLE") == "hook"
    assert secrets.get("MISSING") is None


def test_unique_conflict_detects_database_messages():
    class Conflict(Exception):
        def __init__(self, orig: BaseException):
            self.orig = orig

    assert is_unique_conflict(Conflict(Exception("UNIQUE constraint failed: file_registry")))
    assert is_unique_conflict(Exception("duplicate key value violates unique constraint"))
    assert not is_unique_conflict(Conflict(Exception("NOT NULL constraint failed")))
