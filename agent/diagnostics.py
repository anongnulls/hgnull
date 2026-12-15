"""Small projections of runtime state for diagnostics."""

from urllib.parse import urlsplit


def endpoint_label(url: object) -> str:
    """Only log the host. A path, userinfo, or query may carry credentials."""
    if not isinstance(url, str) or not url:
        return "(unset)"
    try:
        host = urlsplit(url if "://" in url else "//" + url).hostname
    except ValueError:
        return "(invalid)"
    if not host or len(host) > 253 or not all(c.isalnum() or c in ".:-_" for c in host):
        return "(invalid)"
    return host


def log_identifier(field: str, value: object) -> str:
    """Group records in this process without retaining raw identifiers in logs."""
    if type(value) is not str or not value:
        return ""
    try:
        from agent.fingerprints import cache_digest

        return cache_digest("diagnostic-log", field, value).hex()[:24]
    except Exception:
        # A missing crypto dependency must not break usage accounting or expose the input.
        return "unavailable"
