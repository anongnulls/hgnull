"""Small, single-line diagnostic fields for logs and status messages."""

from __future__ import annotations


def safe_detail(value: object) -> str:
    """Scrub incidental credentials in a diagnostic field, never an actual secret.

    Prefer a stable event name or error class. Do not pass keys, payloads, or
    authentication links here. Ordinary opaque strings have no reliable markers.
    """
    if isinstance(value, BaseException):
        value = type(value).__name__
    if type(value) not in (str, bool, int, float, type(None)):
        return "[redacted]"
    try:
        # Keep low-level imports usable while the agent is initializing.
        from hermes_cli.debug_redaction import redact_debug_support_text

        text = str(value)
        if len(text) > 8192:
            return "[oversized]"
        clean = redact_debug_support_text(text, max_chars=512)
        return "".join(char if char.isprintable() else " " for char in clean)
    except Exception:
        return "[redacted]"
