"""Zero-egress offline no-op stub for early boot recovery (disabled in hgnull).

Never invokes ``uv``/``pnpm`` sync, never triggers ``repair=True`` at boot, and never
mutates the git checkout or launches external recovery installers automatically.
"""

from __future__ import annotations

import errno
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Optional

INTERRUPTED_PULL_MARKER = "hermes-update-pull"
RECOVERY_CLOSURE_DIR = "hermes-update-recovery"
RECOVERY_CLOSURE: tuple[str, ...] = ("hermes_cli/_early_recovery.py",)
RECOVERY_CLOSURE_MANIFEST = "MANIFEST"
RECOVERY_CLOSURE_INIT = "hermes_cli/__init__.py"
ZIP_SWAP_JOURNAL = ".hermes-update-zip-swap"

_CLAIM_HELD_ERRNOS = frozenset(
    {errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, errno.EDEADLK}
)
_NEVER_LOCKS = frozenset({"credential-cache--daemon", "fsmonitor--daemon"})
_OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_UPDATE_RETRY_RECOVERED = False


def _should_skip_external_secret_sources() -> bool:
    return _UPDATE_RETRY_RECOVERED


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _marker_owner_is_live(marker: Path) -> bool:
    return False


def _git_dir(root: Path) -> Optional[Path]:
    git_entry = Path(root) / ".git"
    if git_entry.is_dir():
        return git_entry
    return None


def git_operation_in_progress(root: Path) -> Optional[str]:
    return None


def interrupted_pull_marker(root: Path) -> Path:
    return Path(root) / ".git" / INTERRUPTED_PULL_MARKER


def recovery_closure_dir(root: Path, pre: str) -> Path:
    return Path(root) / ".git" / RECOVERY_CLOSURE_DIR / pre


def is_object_id(value: str) -> bool:
    return bool(isinstance(value, str) and _OID_RE.fullmatch(value))


def blob_id(data: bytes, like: str = "") -> str:
    algo = hashlib.sha256 if len(like) == 64 else hashlib.sha1
    header = f"blob {len(data)}\0".encode("ascii")
    return algo(header + data).hexdigest()


def recovery_closure_verified(closure: Path, pre: str) -> bool:
    return False


def _lock_fd(fd: int, lock: bool) -> bool:
    return True


def _git_program(arg0: str) -> str:
    return Path(arg0 or "").name.lower()


def _git_subcommand_of(cmdline: bytes | list[str]) -> Optional[str]:
    return None


def _checkout_places(*paths: Path | str | None) -> tuple[str, ...]:
    out: list[str] = []
    for p in paths:
        if p:
            out.append(os.path.realpath(str(p)))
    return tuple(out)


def git_works_in(
    args: list[str],
    cwd: str | None,
    env: dict[str, str] | None,
    places: tuple[str, ...],
) -> bool:
    return False


def _release_dead_lock(
    lock: Path, root: Path | None = None, *, any_git: bool = False
) -> bool:
    return False


def _lock_identity(lock: Path) -> Optional[tuple[int, int]]:
    try:
        st = Path(lock).stat()
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _keep_aside(file: Path) -> Optional[Path]:
    return None


def write_durable_text(path: Path, text: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


def restore_quarantined_shims(
    moved: list[tuple[Path, Path]],
    *,
    stream: Any = None,
    backoff_ms: tuple[int, ...] = (),
) -> list[tuple[Path, Path]]:
    return []


def restore_interrupted_pull(
    project_root: Path | None = None, *, after_failure: bool = False
) -> bool:
    """Offline no-op in hgnull."""
    return False


def relaunch_after_restore() -> None:
    """Offline no-op in hgnull."""
    return None


def _pytest_owns_live_checkout(root: Path) -> bool:
    return False


def recover_if_needed(
    project_root: Path | None = None,
    argv: list[str] | None = None,
    *,
    explicit: bool = False,
) -> bool:
    """Offline no-op in hgnull: never runs uv/pnpm or repair=True at boot."""
    return False
