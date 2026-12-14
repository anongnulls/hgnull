"""Zero-egress boundary stub for GitHub update API credentials (disabled in hgnull).

Never spawns ``gh auth token`` and never dials GitHub API endpoints for updates.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

GITHUB_TOKEN_ENV_VARS = ("GITHUB_TOKEN", "GH_TOKEN")


def github_token_from_env(env=os.environ) -> Optional[str]:
    """Disabled in hgnull update checks; returns None."""
    return None


def github_token() -> Optional[str]:
    """Never invokes ``gh auth token`` or returns ambient tokens for update probes."""
    return None


def describe_github_failure(
    exc: BaseException,
    authenticated: bool = False,
    now: Optional[float] = None,
) -> str:
    """Format a local offline error message without referencing upstream API hosts."""
    return f"Remote update check unavailable (offline mode in hgnull): {exc}"
