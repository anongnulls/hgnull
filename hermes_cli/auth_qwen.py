"""Qwen OAuth boundary stub (disabled in hgnull).

Never reads or overwrites ``~/.qwen/oauth_creds.json`` and performs zero network refresh calls.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from hermes_cli.auth_constants import (
    AuthError,
    DEFAULT_QWEN_BASE_URL,
    QWEN_ACCESS_TOKEN_REFRESH_SKEW_SECONDS,
    _qwen_err,
)

logger = logging.getLogger("hermes_cli.auth")

QWEN_OAUTH_DISCONTINUED = (
    "External Qwen CLI OAuth credential adoption (~/.qwen/oauth_creds.json) is disabled in hgnull. "
    "Configure an API-key provider in `hgnull model` instead."
)


def _qwen_cli_auth_path() -> Path:
    return Path.home() / ".qwen" / "oauth_creds.json"


def _read_qwen_cli_tokens() -> dict[str, Any]:
    raise _qwen_err(QWEN_OAUTH_DISCONTINUED, "qwen_auth_disabled")


def _save_qwen_cli_tokens(tokens: dict[str, Any]) -> Path:
    raise _qwen_err(QWEN_OAUTH_DISCONTINUED, "qwen_auth_disabled")


def _qwen_access_token_is_expiring(
    expiry_date_ms: Any, skew_seconds: int = QWEN_ACCESS_TOKEN_REFRESH_SKEW_SECONDS
) -> bool:
    return True


def _refresh_qwen_cli_tokens(
    tokens: dict[str, Any], timeout_seconds: float = 20.0
) -> dict[str, Any]:
    raise _qwen_err(QWEN_OAUTH_DISCONTINUED, "qwen_auth_disabled")


def _mark_qwen_oauth_active(creds: dict[str, Any]) -> None:
    return None


def _qwen_base_url() -> str:
    return os.getenv("HGNULL_QWEN_BASE_URL", "").strip().rstrip("/") or DEFAULT_QWEN_BASE_URL


def resolve_qwen_runtime_credentials(
    *,
    force_refresh: bool = False,
    refresh_if_expiring: bool = True,
    refresh_skew_seconds: int = QWEN_ACCESS_TOKEN_REFRESH_SKEW_SECONDS,
) -> dict[str, Any]:
    raise _qwen_err(QWEN_OAUTH_DISCONTINUED, "qwen_auth_disabled")


def get_qwen_auth_status() -> dict[str, Any]:
    return {
        "logged_in": False,
        "auth_file": "",
        "error": QWEN_OAUTH_DISCONTINUED,
    }
