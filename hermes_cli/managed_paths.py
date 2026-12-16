"""Filesystem identity checks shared by dashboard routes and Kanban workers."""

from __future__ import annotations

import os
from pathlib import Path


MANAGED_FILES_ROOT_ENV = "HGNULL_DASHBOARD_FILES_ROOT"


def _root_ancestor(root: Path, target: Path) -> Path | None:
    """Find the root-length prefix, respecting native separator and case rules."""
    depth = len(target.parts) - len(root.parts)
    if depth < 0:
        return None
    ancestor = target.parents[depth - 1] if depth else target
    return ancestor if os.path.normcase(ancestor) == os.path.normcase(root) else None


def path_is_under(root: Path, target: Path) -> bool:
    """Compare canonical paths, verifying differently spelled ancestors on disk.

    A Windows directory may be case-sensitive even though WindowsPath equality
    folds case. Only the root-length ancestor must exist for a new file.
    """
    ancestor = _root_ancestor(root, target)
    if ancestor is None:
        return False
    if os.fspath(root) == os.fspath(ancestor):
        return True
    try:
        return os.path.samefile(root, ancestor)
    except (OSError, ValueError):
        return False


def check_saved_workspace(path: Path) -> None:
    """Recheck a previously selected dashboard path before Kanban uses it.

    Legacy task rows copy the board's directory and carry no origin marker.
    Check paths matching the configured root, leaving unrelated CLI workspaces
    alone. A later board edit cannot repair an already inherited task path.
    """
    configured = os.environ.get(MANAGED_FILES_ROOT_ENV, "").strip()
    if not configured or not path.is_absolute():
        return
    try:
        configured_path = Path(configured).expanduser().absolute()
        root = configured_path.resolve()
        # A board can retain either the configured spelling or its resolved
        # form when a parent is a symlink or a junction.
        base = root if _root_ancestor(root, path) is not None else configured_path
        if _root_ancestor(base, path) is None:
            return
        if path_is_under(base, path) and path_is_under(root, path.resolve()):
            return
    except (OSError, RuntimeError, ValueError):
        pass
    raise ValueError("Workspace no longer matches the managed files root. Select a new workspace.")
