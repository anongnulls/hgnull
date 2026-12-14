"""Discover and remove native desktop artifacts for the current source checkout."""

import os
from pathlib import Path
import plistlib
import shlex
import shutil
import sys
from xml.parsers.expat import ExpatError

from hermes_constants import get_hermes_home
from pm.filesystem import is_junction


def desktop_userdata_dir() -> Path:
    """The native shell stores its window frame in the active profile."""
    return get_hermes_home() / "desktop-window"


def desktop_install_record() -> Path:
    return get_hermes_home() / "desktop-installed-apps.json"


def _owned_app(app: Path, project: Path) -> bool:
    """Check both bundle identity and the checkout referenced by the generated helper."""
    contents = app / "Contents"
    info = contents / "Info.plist"
    helper = contents / "Helpers" / "hgnull"
    binary = contents / "MacOS" / "hgnull-app"
    try:
        # Never inspect another tree through a redirected bundle or one of its components.
        for path in (app, contents, info, helper.parent, helper, binary.parent, binary):
            if path.is_symlink() or is_junction(path):
                return False
        if not (info.is_file() and binary.is_file() and helper.is_file()):
            return False
        with info.open("rb") as stream:
            meta = plistlib.load(stream)
        if not isinstance(meta, dict) or meta.get("CFBundleIdentifier") != "dev.hgnull.app":
            return False
        if meta.get("CFBundleExecutable") != binary.name:
            return False
        command = shlex.split(helper.read_text(encoding="utf-8").splitlines()[-1])
        return command == [
            "exec", str(project / ".venv/bin/python"), "-I", "-m", "hermes_cli.main",
            "$@", "--ready-fd", "3", "3>&1", "1>/dev/null",
        ]
    except (OSError, ValueError, IndexError, ExpatError, plistlib.InvalidFileException):
        return False


def packaged_gui_app_paths(project_root: Path | None = None) -> list[Path]:
    """Only consider a copy in the directory explicitly selected for installation."""
    from hermes_cli.uninstall import get_project_root

    directory = os.environ.get("HGNULL_APP_INSTALL_DIR", "").strip()
    if not directory:
        return []
    project = project_root or get_project_root()
    parent = project / directory
    if parent.is_symlink() or is_junction(parent):
        return []
    app = parent.resolve() / "hgnull.app"
    return [app] if _owned_app(app, project) else []


def source_built_gui_artifacts(hermes_home: Path, *, project_root: Path | None = None) -> list[Path]:
    """The local app is independent of the dashboard assets shared by the CLI."""
    from hermes_cli.uninstall import get_project_root

    project = project_root or get_project_root()
    app = project / "dist" / "hgnull.app"
    artifacts = []
    if not app.parent.is_symlink() and not is_junction(app.parent) and _owned_app(app, project):
        artifacts.append(app)
    for name in ("desktop-build-stamp.json", "desktop-installed-apps.json"):
        record = hermes_home / name
        if not record.is_symlink() and record.is_file():
            artifacts.append(record)
    return artifacts


def gui_install_summary(hermes_home: Path | None = None) -> dict:
    """JSON-serializable preview of the same artifacts the removal path considers."""
    from hermes_cli.data_cleanup import _refuse_foreign_location, guard_data_removal_home
    from hermes_cli.steward import classify_install
    from hermes_cli.uninstall import get_project_root

    project = get_project_root()
    home = _refuse_foreign_location(hermes_home or get_hermes_home(), project)
    source = source_built_gui_artifacts(home)
    copies = [p for p in packaged_gui_app_paths() if p not in source]
    userdata = home / "desktop-window"
    has_userdata = not userdata.is_symlink() and userdata.is_file()
    if has_userdata or any(p.parent == home for p in source):
        guard_data_removal_home(home, project)
    steward, code_removal_allowed = classify_install(project)
    return {
        "hermes_home": str(home),
        "agent_installed": (project / "hermes_cli").is_dir() or (project / ".venv").is_dir(),
        "gui_installed": bool(source or copies or has_userdata),
        "source_built_artifacts": [str(p) for p in source],
        "packaged_app_paths": [str(p) for p in copies],
        "userdata_dir": str(userdata),
        "userdata_exists": has_userdata,
        "platform": sys.platform,
        "steward": steward,
        "code_removal_allowed": code_removal_allowed,
    }


def gui_is_installed(hermes_home: Path) -> bool:
    return gui_install_summary(hermes_home)["gui_installed"]


def _remove_path(path: Path) -> bool:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir() and not is_junction(path):
        shutil.rmtree(path)
    else:
        return False
    return True


def gui_targets(summary: dict, *, remove_userdata: bool) -> list[Path]:
    paths = [Path(p) for p in (*summary["source_built_artifacts"], *summary["packaged_app_paths"])]
    if remove_userdata and summary["userdata_exists"]:
        paths.append(Path(summary["userdata_dir"]))
    return paths


def uninstall_gui(hermes_home: Path | None = None, *, remove_userdata: bool = True) -> list[Path]:
    """Recheck the app's ownership before deleting it. Propagate partial removal failures."""
    summary = gui_install_summary(hermes_home)
    removed: list[Path] = []
    for path in gui_targets(summary, remove_userdata=remove_userdata):
        if _remove_path(path):
            print(f"Removed {path}")
            removed.append(path)
    return removed
