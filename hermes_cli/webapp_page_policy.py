"""Strict Content-Security-Policy headers for hgnull dashboard and webapp HTML responses."""

from __future__ import annotations

import base64
import hashlib

from fastapi import Request

STRICT_DASHBOARD_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


def page_headers(request: Request, html: str, headers: dict, bootstrap: str = "") -> dict:
    """Attach strict zero-egress CSP and nosniff headers to HTML responses."""
    policy = STRICT_DASHBOARD_CSP
    if bootstrap:
        digest = base64.b64encode(hashlib.sha256(bootstrap.encode()).digest()).decode()
        policy = policy.replace("script-src 'self'", f"script-src 'self' 'sha256-{digest}'")
    return {
        **headers,
        "Content-Security-Policy": policy,
        "X-Content-Type-Options": "nosniff",
    }
