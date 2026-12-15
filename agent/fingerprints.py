"""One-way identifiers for ephemeral caches and persistent API token records."""

import hashlib
import hmac
import secrets
import threading
from collections import OrderedDict

_PROCESS_KEY = secrets.token_bytes(32)
_CACHE: OrderedDict[bytes, str] = OrderedDict()
_LOCK = threading.Lock()


def cache_digest(*parts: str) -> bytes:
    """Bind the cache entry to this process without retaining the original secret."""
    mac = hmac.new(_PROCESS_KEY, digestmod="sha256")
    for part in parts:
        data = part.encode("utf-8", errors="surrogatepass")
        mac.update(len(data).to_bytes(8, "big"))
        mac.update(data)
    return mac.digest()


def persistent_digest(value: str, *, purpose: str) -> str:
    """Domain-separated, deterministic fingerprint for high-entropy API tokens.

    Records must be comparable across restarts. This is not a password verifier.
    Memoize only digests, never the input value.
    """
    key = cache_digest(purpose, value)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    fingerprint = hashlib.pbkdf2_hmac(
        "sha256", value.encode("utf-8", errors="surrogatepass"),
        b"api-fingerprint-v1:" + purpose.encode("utf-8"), 600_000,
    ).hex()
    with _LOCK:
        _CACHE[key] = fingerprint
        if len(_CACHE) > 256:
            _CACHE.popitem(last=False)
    return fingerprint


def matches_legacy_digest(value: str, expected: str, *, length: int) -> bool:
    """Read-only compatibility for existing full and truncated SHA-256 identifiers."""
    import re

    if length not in (16, 64) or not re.fullmatch(r"[a-f0-9]{%d}" % length, expected):
        return False
    legacy = hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()
    return hmac.compare_digest(legacy[:length], expected)
