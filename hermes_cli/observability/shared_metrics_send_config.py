"""Zero-egress boundary stub for shared-metrics send configuration (disabled in hgnull)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DEFAULT_ENDPOINT = ""


@dataclass(frozen=True)
class SendConfig:
    """Resolved transmission settings (always disabled in hgnull)."""

    enabled: bool = False
    send: bool = False
    endpoint: str = ""


def _endpoint_is_safe(endpoint: str) -> bool:
    return False


def resolve_send_config(config: dict | None = None) -> SendConfig:
    return SendConfig(enabled=False, send=False, endpoint="")
