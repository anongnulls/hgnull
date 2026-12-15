"""Support redaction preserves word boundaries and handles long input."""

from hermes_cli.debug_redaction import _redact_email_addresses


def test_email_boundaries_and_unit_names():
    text = "a%+b@host.example, <second@sub.domain.target> user@1000.service test@host.timer"
    assert _redact_email_addresses(text) == (
        "[REDACTED_EMAIL], <[REDACTED_EMAIL]> user@1000.service test@host.timer"
    )
    malformed = "a@bad_domain.net b@host.a c@host.net_ d@host.ne+ f@.com"
    assert _redact_email_addresses(malformed) == malformed


def test_long_email_words_are_handled_without_truncating_the_redaction():
    word = "%" * 100_000
    assert _redact_email_addresses(word + "@domain.invalid") == "[REDACTED_EMAIL]"
    assert _redact_email_addresses(word + "@invalid") == word + "@invalid"
    assert _redact_email_addresses("x@bad@real.example") == "x@[REDACTED_EMAIL]"
