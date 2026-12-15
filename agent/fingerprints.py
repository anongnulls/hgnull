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
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.kbkdf import CounterLocation, KBKDFHMAC, Mode

    # SP 800-108 counter-mode KDF. The only key material is an unpredictable
    # per-process key. Credential fields are length-framed context, so even
    # low-entropy inputs cannot be tested offline against a leaked identifier.
    context = bytearray()
    for part in parts:
        data = part.encode("utf-8", errors="surrogatepass")
        context.extend(len(data).to_bytes(8, "big"))
        context.extend(data)
    kdf = KBKDFHMAC(
        algorithm=hashes.SHA256(), mode=Mode.CounterMode, length=32,
        rlen=4, llen=4, location=CounterLocation.BeforeFixed,
        label=b"runtime-cache-v1", context=bytes(context), fixed=None,
    )
    return kdf.derive(_PROCESS_KEY)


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
    # Old records contain a truncated or full SHA256 value. The verifier
    # never exports this reusable digest. Bind both candidates to this
    # process before comparing and never write the legacy format.
    from cryptography.hazmat.primitives import hashes

    verifier = hashes.Hash(hashes.SHA256())
    verifier.update(value.encode("utf-8", errors="surrogatepass"))
    candidate = verifier.finalize().hex()[:length]
    return hmac.compare_digest(cache_digest("legacy", candidate), cache_digest("legacy", expected))
