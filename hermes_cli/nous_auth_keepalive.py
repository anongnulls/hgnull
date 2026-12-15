"""Zero-egress boundary stub for Nous auth keepalive thread (disabled in hgnull)."""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

NOUS_AUTH_KEEPALIVE_INTERVAL_SECONDS = 0
NOUS_AUTH_KEEPALIVE_MIN_INTERVAL_SECONDS = 60
NOUS_AUTH_KEEPALIVE_TICKS_PER_LIFETIME = 4
NOUS_AUTH_KEEPALIVE_INITIAL_DELAY_SECONDS = 60
NOUS_AUTH_KEEPALIVE_INTERVAL_CONFIG_KEY = "keepalive_interval_seconds"


def refresh_nous_auth_keepalive_once(
    *,
    min_key_ttl_seconds: int = 0,
    min_access_ttl_seconds: Optional[int] = None,
    timeout_seconds: Optional[float] = None,
) -> bool:
    return False


def start_nous_auth_keepalive(
    *,
    interval_seconds: Optional[int] = None,
    initial_delay_seconds: int = NOUS_AUTH_KEEPALIVE_INITIAL_DELAY_SECONDS,
    min_key_ttl_seconds: int = 0,
    timeout_seconds: Optional[float] = None,
) -> None:
    return None


def stop_nous_auth_keepalive(timeout: float = 5.0) -> None:
    return None
