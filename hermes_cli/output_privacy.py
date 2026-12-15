"""Protect diagnostic text without changing table layout or serialised result types."""

from __future__ import annotations

from urllib.parse import urlsplit


def display_text(text: str) -> str:
    """Keep multiline CLI output and styling, removing credentials even in embedded URLs."""
    try:
        from agent.redact import redact_sensitive_text

        return redact_sensitive_text(text, force=True, redact_url_credentials=True, keep_phone_numbers=True)
    except Exception:
        return "[redacted]"


def display_endpoint(value: str) -> str:
    """Show an endpoint without URL authority credentials, query parameters or fragments."""
    try:
        if not isinstance(value, str) or not value.isprintable() or "\\" in value:
            return "[invalid endpoint]"
        url = urlsplit(value)
        if url.scheme not in ("http", "https", "ws", "wss") or not url.hostname or url.port == 0:
            return "[invalid endpoint]"
        address = url.netloc.rsplit("@", 1)[-1]
        return display_text(url._replace(netloc=address, query="", fragment="").geturl())
    except (TypeError, ValueError):
        return "[invalid endpoint]"


def display_fields(value, *, depth: int = 0):
    """Filter string fields in an already masked config or result, preserving JSON types."""
    if depth > 64:
        return "[redacted]"
    if isinstance(value, dict):
        return {display_text(key) if isinstance(key, str) else key: display_fields(v, depth=depth + 1)
                for key, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [display_fields(v, depth=depth + 1) for v in value]
    return display_text(value) if isinstance(value, str) else value


def display_payload(value):
    """Redact structured results before serialisation, including credentials in URL leaves."""
    from agent.redact_structured import redact_structured

    return display_fields(redact_structured(value))
