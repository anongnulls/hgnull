"""Zero-egress boundary stub for the welcome free-tier trial (disabled in hgnull)."""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger("hermes_cli.auth")


def provider_configured() -> bool:
    """Return True if a non-guest inference provider is configured locally."""
    try:
        from hermes_cli.auth import resolve_provider
        from hermes_cli.auth_constants import AuthError

        try:
            resolve_provider("auto", skip_free_tier=True)
            return True
        except AuthError:
            return False
    except Exception:
        return False


def inference_available(*, assume_fresh: bool = False) -> bool:
    return provider_configured()


def claim_blocker(
    *,
    assume_fresh: bool = False,
    configured: Optional[bool] = None,
    surface: str = "desktop",
) -> Optional[str]:
    return "welcome trial is disabled in hgnull"


def claim_desktop_free_tier(
    *,
    assume_fresh: bool = False,
    force: bool = False,
    surface: str = "desktop",
) -> Optional[dict[str, Any]]:
    return None


def settle_interrupted_claim() -> bool:
    return False
