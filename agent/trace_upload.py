"""Trace upload stub for hgnull — remote trace uploads are permanently disabled.

Preserves all public symbols so CLI/gateway callers never hit ImportError,
while ensuring zero huggingface_hub imports and zero network egress.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_DATASET_NAME = "hgnull-traces"
_DISABLED_MESSAGE = "Trace upload is permanently disabled in hgnull (zero-egress build)."


class TraceRedactionError(RuntimeError):
    """Raised when a trace cannot be safely redacted before upload."""


def build_trace_jsonl(
    messages: list[dict[str, Any]],
    *,
    session_id: str,
    model: str = "",
    cwd: str = "",
    redact: bool = True,
) -> str:
    """Disabled stub: trace serialization for remote upload is disabled in hgnull."""
    return ""


def _do_upload(
    jsonl: str,
    *,
    token: str,
    session_id: str,
    dataset_name: str = DEFAULT_DATASET_NAME,
    private: bool = True,
) -> str:
    """Disabled stub: never imports huggingface_hub or performs uploads."""
    return _DISABLED_MESSAGE


def load_session_messages(session_id: str, db_path=None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Disabled stub."""
    return [], {}


def upload_session_trace(
    session_id: str,
    *,
    model: str = "",
    cwd: str = "",
    redact: bool = True,
    private: bool = True,
    dataset_name: str = DEFAULT_DATASET_NAME,
    db_path=None,
    token: Optional[str] = None,
) -> str:
    """Disabled stub: returns a clear status string with zero network I/O."""
    return _DISABLED_MESSAGE
