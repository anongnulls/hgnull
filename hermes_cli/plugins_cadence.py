"""Zero-egress boundary stub for plugin update cadence (disabled in hgnull)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

_MARKERS_DIR = "plugin-update-checks"
_DEFAULT_INTERVAL_HOURS = 0


def snapshot_installs(plugins_dir: Path) -> dict[str, Any]:
    return {}


def record_check_results(results: list, checked_installs: dict) -> None:
    return None


def cached_git_updates(install_metadata: dict) -> dict[str, Any]:
    return {}


def check_interval_hours(config_get: Callable | None = None) -> float:
    return 0.0


def auto_apply_enabled(config_get: Callable | None = None) -> bool:
    return False


def check_due(
    now: Optional[float] = None,
    interval_hours: Optional[float] = None,
    config_get: Callable | None = None,
) -> bool:
    return False


def run_scheduled_check(
    *,
    run_checks_fn: Callable[..., list],
    plugins_dir: Path,
    apply_updates_fn: Optional[Callable[[str], None]] = None,
    log: Any = None,
    config_get: Callable | None = None,
    now: Optional[float] = None,
) -> list:
    return []


def maybe_run_gateway_check(
    *,
    run_checks_fn: Optional[Callable[..., list]] = None,
    apply_updates_fn: Optional[Callable[[str], None]] = None,
    plugins_dir: Optional[Path] = None,
    log: Any = None,
    now: Optional[float] = None,
) -> None:
    return None
