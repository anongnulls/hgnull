from utils.safe_diagnostics import safe_detail


def test_diagnostics_scrub_url_and_header_values():
    detail = safe_detail("https://example.test/a?token=sample-value")
    assert "example.test" in detail and "sample-value" not in detail
    assert "sample-value" not in safe_detail("Authorization: Bearer sample-value")


def test_diagnostics_keep_metadata_without_object_contents():
    assert safe_detail(RuntimeError("private data")) == "RuntimeError"
    assert safe_detail({"key": "private data"}) == "[redacted]"
    assert safe_detail("retry\r\n\x1b[1m") == "retry   [1m"
    assert safe_detail("x" * 8193) == "[oversized]"
    assert len(safe_detail("x" * 1024)) <= 512


def test_diagnostics_fail_closed(monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("unavailable")

    monkeypatch.setattr("hermes_cli.debug_redaction.redact_debug_support_text", broken)
    assert safe_detail("sensitive input") == "[redacted]"
