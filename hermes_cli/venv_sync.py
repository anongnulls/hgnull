"""Zero-egress offline no-op stub for PM venv dependency sync (disabled in hgnull).

Never invokes ``uv``/``pnpm`` sync, never modifies ``~/.local/bin``, and never triggers
automatic runtime repair at boot.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

COMPLETION_RETRY_BACKOFF_ATTEMPTS = 2
COMPLETION_RETRY_BACKOFF_SECONDS = 15 * 60
COMPLETION_RETRY_MAX_ATTEMPTS = 6


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _is_sealed(project_root: Path) -> bool:
    return False


def check_runtime(project_root: Path) -> str | None:
    """Offline no-op: never triggers PM activation/repair warnings at boot."""
    return None


def publish_launchers(project_root: Path, *, create: bool = True) -> None:
    """Disabled in hgnull: never writes launchers into user PATH directories."""
    return None


def sync(project_root: Path | None = None, *, check: bool = False) -> dict:
    """Offline no-op: never invokes uv/pnpm sync."""
    return {"state": "disabled", "ok": True}


def collect_superseded_generations(project_root: Path) -> None:
    return None


def completion_pending_path(project_root: Path) -> Path:
    return Path(project_root) / ".hgnull-completion-disabled"


def arm_completion(project_root: Path) -> Path:
    return completion_pending_path(project_root)


def record_failed_sync(project_root: Path) -> None:
    return None


def dependency_sync_failed(project_root: Path) -> bool:
    return False


def completion_retry_state(project_root: Path, *, now: Any = None) -> tuple[bool, int, int]:
    return (False, 0, 0)


def unbootable_launch_exit_code(project_root: Path) -> int:
    return 0


def clear_completion(root: Path) -> None:
    return None


def refuse_foreign_owned_venv(project_root: Path) -> None:
    return None


def prepare_launch(project_root: Path, argv: list[str]) -> Path | None:
    """Offline no-op: never triggers uv/pnpm sync or re-exec at boot."""
    return None


def relaunch_command(
    python: Path,
    root: Path,
    argv: list[str],
    original: list[str],
    module: str | None,
) -> list[str]:
    if module:
        return [str(python), "-m", module, *argv[1:]]
    return [str(python), *argv]


def main(argv: list | None = None) -> int:
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
