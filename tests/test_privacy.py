"""What must never reach the database, and which line of a failure is worth keeping."""
import pytest

from openreflex.privacy import error_signature, redact


@pytest.mark.parametrize("text, secret", [
    ("could not connect to postgres://admin:hunter22@db.example.com/app", "hunter22"),
    ("AWS_SECRET_ACCESS_KEY=abcd/efgh1234 is invalid", "abcd/efgh1234"),
    ("aws_access_key_id: AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGHIJKLMNOP"),
    ("deploy --password hunter22 failed", "hunter22"),
    ("Authorization: Basic aHVudGVyMjI6eA==", "aHVudGVyMjI6eA"),
    ("Authorization: Bearer abc.def-ghi", "abc.def-ghi"),
    ('{"password": "hunter 22", "user": "a"}', "hunter 22"),
    ("slack said no to xoxb-123456789-abcdef", "xoxb-123456789-abcdef"),
    ("token=ghp_abcdefghij1234567890", "ghp_abcdefghij1234567890"),
])
def test_secrets_are_masked(text, secret):
    assert secret not in redact(text) and "[REDACTED]" in redact(text)
    assert secret not in (error_signature("Error: " + text) or "")


@pytest.mark.parametrize("text", [
    "Fix the password reset page", "basic functionality of the token budget", "see https://example.com:8080/a/b",
    "tests/test_token.py::test_secret_rotation failed", "mail someone@example.com about api keys",
])
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text


def test_the_failed_test_is_kept_with_its_file():
    one, other = (error_signature(f"FAILED tests/{part}/test_a.py::test_get - KeyError: 'x'\n1 failed in 0.1s")
                  for part in ("unit", "api"))
    assert one != other and "tests/unit/test_a.py::test_get" in one
    assert error_signature("  \u2716 adds two numbers (0.5ms)\n\u2139 fail 1\n[ELIFECYCLE] Test failed. See above for more "
                           "details.") == "\u2716 adds two numbers (<n>)"
    assert error_signature(r"cannot open C:\Users\me\secret.txt") == "cannot open <path>"


def test_fewer_failures_are_not_the_same_failure():
    five, four = (error_signature(f"FAILED tests/test_a.py::test_f - assert 1 == 2\n{n} failed, 1 passed in 0.1s")
                  for n in (5, 4))
    assert five.endswith("(and 4 more)") and four.endswith("(and 3 more)")
