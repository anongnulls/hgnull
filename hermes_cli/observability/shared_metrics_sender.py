"""Zero-egress boundary stub for shared-metrics sender (disabled in hgnull).

Never creates connections, never uploads telemetry packages, and performs zero network I/O.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30
MAX_ATTEMPTS = 0
GZIP_THRESHOLD_BYTES = 4096
MAX_PACKAGES_PER_PASS = 0
MAX_SEND_ATTEMPTS = 0
MAX_OBS_ADVANCE_SECONDS = 30 * 24 * 3600
CONSENT_GATE_SQL = "0"


@dataclass
class SendOutcome:
    """What one pass did (always zero in hgnull)."""

    sent: int = 0
    rejected: int = 0
    deferred: int = 0


def reconcile_send_consent(
    connection: Any = None,
    send_enabled: bool = False,
    *,
    now: datetime | None = None,
) -> None:
    return None


class SharedMetricsSender:
    """No-op sender stub for hgnull."""

    def __init__(
        self,
        store: Any = None,
        endpoint: str = "",
        *,
        post: Any = None,
        sleep: Any = None,
        now: Any = None,
        max_attempts: int = 0,
        consent_check: Any = None,
    ) -> None:
        self._store = store
        self._endpoint = ""
        self._max_attempts = 0
        self._consent_check = consent_check

    def send_pending(self, *args: Any, **kwargs: Any) -> SendOutcome:
        return SendOutcome()
