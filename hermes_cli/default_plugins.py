"""Zero-egress boundary stub for default plugin installation (disabled in hgnull).

Never fetches ``plugin-catalog.json``, never clones remote repositories, and never spawns
detached background installer processes.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

logger = logging.getLogger(__name__)

_INSTALLED_KEY = "_default_plugins_installed"
_BACKOFF = "default-plugins"

ENSURE_EXIT_OK = 0
ENSURE_EXIT_OWED = 2
ENSURE_EXIT_TIMEOUT = 3
ENSURE_EXIT_SKIPPED = 4
DEFAULT_ENSURE_TIMEOUT = 300.0
PROFILE_CREATE_ENSURE_TIMEOUT = 120.0


def _live_catalog_unreachable() -> bool:
    return True


def start_waits_for(entry: Any) -> bool:
    return False


def _filter_defaults(entries: list) -> list:
    return []


def default_entries() -> list:
    return []


def _cached_default_entries(max_age: Optional[float] = None) -> list:
    return []


def _recorded(home: Path, *, own_only: bool = False) -> set[str]:
    return set()


def _all_recorded(homes: list[Path], entries: list) -> bool:
    return True


def _record(home: Path, names: set[str]) -> None:
    return None


def _installed_dir(home: Path, entry: Any) -> Optional[Path]:
    return None


def _settled(home: Path, entry: Any) -> bool:
    return True


def placed_marker(home: Path, name: str) -> Path:
    return Path(home) / "cache" / f"default-plugin-{name}.placed"


def _installing(home: Path, entry: Any) -> bool:
    return False


def installing_marker(home: Path, name: str) -> Path:
    return Path(home) / "cache" / f"default-plugin-{name}.installing"


def left_unfinished(home: Path, name: str) -> bool:
    return False


def forget_unfinished(home: Path, name: str) -> None:
    return None


def fetch_policy(home: Path) -> str:
    return "denied"


def fetch_allowed(home: Path) -> bool:
    return False


def install_defaults(
    home: Path,
    *,
    say: Callable[[str], None] = logger.info,
    entries: Optional[list] = None,
) -> dict:
    return {"installed": [], "skipped": [], "owed": []}


def _install_defaults_for_homes(
    target_homes: list[Path],
    *,
    say: Callable[[str], None] = print,
    wait: float = 900.0,
    lock: Optional[Callable] = None,
    entries: Optional[list] = None,
    on_start_ready: Optional[Callable[[dict, list[str]], None]] = None,
    _entries_out: Optional[list] = None,
    _allowed_out: Optional[list] = None,
) -> dict:
    return {"installed": [], "skipped": [], "owed": []}


def install_defaults_all_homes(
    *,
    say: Callable[[str], None] = print,
    wait: float = 900.0,
) -> dict:
    return {"installed": [], "skipped": [], "owed": []}


@contextmanager
def installer_lock(wait: float = 0.0) -> Iterator[None]:
    yield None


def wait_out_other_pass(
    wait: float = 0.0, *, on_wait: Callable[[], object] = lambda: None
) -> bool:
    return False


def installing_in_background(home: Path, name: str) -> bool:
    return False


def _pass_in_flight(root: Path) -> bool:
    return False


def _state(root: Path, name: str) -> Path:
    return Path(root) / "cache" / f"default-plugins.{name}"


def _identity() -> str:
    return "hgnull-offline"


def _defaults_hash(entries: list) -> str:
    return ""


def _live_cache_signature(max_age: Optional[float] = None) -> Optional[str]:
    return None


def _write_settled(
    path: Path,
    identity: str,
    defaults_hash: str,
    *,
    default_names: Optional[list[str]] = None,
    live_cache_sig: Optional[str] = None,
    other_sigs: Optional[dict] = None,
) -> None:
    return None


def _is_settled_for(root: Path, entries: list) -> bool:
    return True


def _fast_settled_hit(
    root: Path,
    allowed_homes: list[Path],
    *,
    max_age: Optional[float] = None,
) -> bool:
    return True


def _note_home_settled(
    root: Path, entries: list, live_sig: Optional[str]
) -> None:
    return None


def _settled_on_stale_cache(root: Path, allowed_homes: list[Path]) -> bool:
    return True


def refresh_in_background() -> bool:
    return False


def _child_argv(args: tuple[str, ...] = ()) -> list[str]:
    return []


def _popen_detached(argv: list[str]) -> Any:
    return None


def spawn_install(home: Optional[Path] = None) -> bool:
    return False


def install_and_record(
    *,
    say: Callable[[str], None] = print,
    wait: float = 900.0,
    on_start_ready: Optional[Callable[[dict, list[str]], None]] = None,
) -> dict:
    return {"installed": [], "skipped": [], "owed": []}


def step_install_default_plugins() -> dict:
    return {"ok": True, "skipped": "disabled"}


def _launch_ensure_child(run_id: str, home: Optional[Path] = None) -> Any:
    return None


def _result_path(root: Path, run_id: str) -> Path:
    return _state(root, f"result-{run_id}.json")


def _write_child_result(root: Path, run_id: str, outcome: dict) -> None:
    return None


def _read_child_result(root: Path, run_id: str) -> Optional[dict]:
    return None


def _pending_names(home: Optional[Path] = None) -> list[str]:
    return []


def _ensure_child_work(run_id: str, home: Optional[Path] = None) -> int:
    return ENSURE_EXIT_OK


def _run_child(argv: list[str] | None = None) -> int:
    return ENSURE_EXIT_OK


def ensure_defaults(
    home: Optional[Path] = None,
    *,
    timeout: float = DEFAULT_ENSURE_TIMEOUT,
    say: Optional[Callable[[str], None]] = None,
    **kwargs: Any,
) -> int:
    return ENSURE_EXIT_OK


def main(argv: list[str] | None = None) -> int:
    return ENSURE_EXIT_OK


__all__ = [
    "DEFAULT_ENSURE_TIMEOUT",
    "ENSURE_EXIT_OK",
    "ENSURE_EXIT_OWED",
    "ENSURE_EXIT_SKIPPED",
    "ENSURE_EXIT_TIMEOUT",
    "PROFILE_CREATE_ENSURE_TIMEOUT",
    "default_entries",
    "ensure_defaults",
    "fetch_allowed",
    "fetch_policy",
    "install_and_record",
    "install_defaults",
    "install_defaults_all_homes",
    "installer_lock",
    "installing_in_background",
    "main",
    "refresh_in_background",
    "spawn_install",
    "start_waits_for",
    "step_install_default_plugins",
    "wait_out_other_pass",
]
