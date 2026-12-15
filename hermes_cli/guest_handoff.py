"""Zero-egress boundary stub for guest account handoff (disabled in hgnull)."""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger("hermes_cli.auth")

HANDOFF_FILENAME = "guest_handoff.json"
CLAIM_TIMEOUT_SECONDS = 10.0


def note_store_write(auth_store: dict[str, Any], provider_id: str, state: Any) -> None:
    return None


def note_replacement(previous: Any, new: Any) -> None:
    return None


def drain() -> list[dict[str, Any]]:
    return []


def start_worker() -> None:
    return None


def stop_worker(timeout: float = 5.0) -> None:
    return None


def public_view(record: dict[str, Any]) -> dict[str, Any]:
    return {}


def handoff_status() -> dict[str, Any]:
    return {"state": "idle"}


def record_status(anon_token: str) -> Optional[dict[str, Any]]:
    return None


def wire_status(status: dict[str, Any]) -> dict[str, Any]:
    return {}


def status_lines(status: dict[str, Any]) -> list[str]:
    return []


def result_lines(status: dict[str, Any]) -> list[str]:
    return []
