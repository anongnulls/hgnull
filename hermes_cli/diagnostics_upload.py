"""Zero-egress boundary stub for diagnostics bundle uploads (disabled in hgnull)."""

from __future__ import annotations

NAS_BASE = ""
_REQUEST_TIMEOUT = 30
_UPLOAD_TIMEOUT = 120
_USER_AGENT = "hgnull/debug"


def request_upload_url(
    content_type: str = "application/gzip", size_bytes: int | None = None
) -> dict:
    raise RuntimeError("Diagnostics bundle upload is disabled in hgnull.")


def put_bundle(
    upload_url: str, data: bytes, content_type: str = "application/gzip"
) -> None:
    raise RuntimeError("Diagnostics bundle upload is disabled in hgnull.")


def share_to_nous(report_bundle: bytes) -> dict:
    raise RuntimeError("Diagnostics bundle upload is disabled in hgnull.")
