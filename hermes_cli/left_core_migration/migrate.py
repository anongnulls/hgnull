"""Zero-egress hard no-op stub for left-core plugin migration (disabled in hgnull).

Never fetches ``plugin-catalog.json``, never clones plugins, and never mutates user config.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

_SCOPED_KEY = "_left_core_scoped"
_INSTALLED_KEY = "_left_core_installed"
_DEFAULT_INSTALLED_KEY = "_default_plugins_installed"
_USED_KEY = "_left_core_used"


def serve_notices_on_stderr() -> None:
    return None


def record_core_use(
    home: Path, config: dict, version: int, *, first_stamp: bool = False
) -> bool:
    return False


def _stamp_created(home: Path, config: dict) -> Optional[int]:
    return None


def _install_into(home: Path, *, consent: Optional[bool] = None) -> Callable[[str], dict]:
    def _noop(_spec: str) -> dict:
        return {"ok": False, "error": "Remote plugin migration is disabled in hgnull."}

    return _noop


def _first_cause(error: str) -> str:
    text = (error or "").strip()
    return text.splitlines()[0] if text else ""


def migrate_home(
    home: Path,
    *,
    install: Optional[Callable[[str], dict]] = None,
    say: Callable[[str], None] = print,
    process_env: bool = False,
) -> list[str]:
    return []


def migrate_all_homes(*, say: Callable[[str], None] = print) -> list[str]:
    return []


def settings_fingerprint(home: Path) -> str:
    return ""


def recover_at_startup(
    *,
    say: Optional[Callable[[str], None]] = None,
    gateway_start: bool = False,
) -> list[str]:
    return []


def recover_for_provider(name: Optional[str]) -> None:
    return None


def recover_for_platform(name: Optional[str]) -> None:
    return None


def recover_for_command(name: Optional[str]) -> None:
    return None
