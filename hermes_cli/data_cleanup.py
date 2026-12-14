"""Data-only deletion separates user state from the runtime that must survive."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import stat

from hermes_constants import profile_layout_root
from pm.filesystem import is_junction


@dataclass(frozen=True)
class DataRemovalPlan:
    home: Path
    remove: tuple[Path, ...]
    keep: tuple[Path, ...]


# Retain a marker after a data-only wipe so a later full uninstall can
# recognize an otherwise empty directory.
_DATA_REMOVED_RECORD = ".hgnull-data-removed"
_STATE_DB_TABLES = frozenset({"schema_version", "sessions", "messages"})


def _is_hermes_config(path: Path) -> bool:
    """A config.yaml hgnull wrote (it always stamps ``_config_version``) or one holding only
    keys hgnull reads: a project's own config.yaml carries keys of its own. Read as the local
    file even under the remote config backend: ownership is about the directory on disk."""
    import hermes_yaml as yaml

    from hermes_cli.config_backend import local_file_layer
    from hermes_cli.config_defaults import DEFAULT_CONFIG

    backend, home = local_file_layer(path)
    try:
        doc = backend.read_user_doc(home)
    except (OSError, ValueError, yaml.YAMLError):
        return False  # an unreadable file proves nothing
    doc = {} if doc is None else doc
    if not isinstance(doc, dict):
        return False
    if "_config_version" in doc:
        return True
    # An empty YAML file, or a few common settings, can belong to any project.
    home = path.parent
    return set(doc) <= set(DEFAULT_CONFIG) and (
        home.name == ".hgnull"
        or (home.parent.name == "profiles" and (
            home.parent.parent.name == ".hgnull" or _hermes_marker(home.parent.parent) is not None
        ))
        or any(not (home / d).is_symlink() and (home / d).is_dir() for d in ("sessions", "memories"))
    )


def _is_hermes_auth_store(path: Path) -> bool:
    import json

    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and isinstance(doc.get("providers"), dict)


def _is_hermes_state_db(path: Path) -> bool:
    """A SQLite file holding the tables hgnull's session store has created since its first
    version; any app may keep its own SQLite file under this name."""
    import sqlite3
    from contextlib import closing

    try:
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error:
        return False
    return _STATE_DB_TABLES <= tables


_MARKER_CHECKS = {
    "config.yaml": _is_hermes_config,
    "auth.json": _is_hermes_auth_store,
    "state.db": _is_hermes_state_db,
    _DATA_REMOVED_RECORD: lambda path: True,
}


def _hermes_marker(home: Path) -> str | None:
    """The first marker file in ``home`` that carries hgnull's own content, else None."""
    for name, carries_hermes_content in _MARKER_CHECKS.items():
        path = home / name
        if not path.is_symlink() and path.is_file() and carries_hermes_content(path):
            return name
    return None


def _refuse_foreign_location(home: Path, project: Path) -> Path:
    """Return the canonical home, or refuse one whose removal would reach a filesystem root, the
    user's home or any ancestor of it, or the install directory. A link anywhere in the path is
    followed: the checks run on the directory that would be emptied."""
    # Generic config, database and authentication formats are shared across
    # products. Reject foreign roots before testing any of their marker files.
    def check_location(path: Path) -> None:
        parts = tuple(part.casefold() for part in path.parts)
        if any(part in {
            ".hermes", ".pi", ".opencode", ".agents", ".claude", ".codex",
            ".gemini", ".cursor", ".ssh", ".gnupg",
        } for part in parts) or any(
            pair in {(".config", "opencode"), (".local", "bin"), ("library", "launchagents"),
                     (".cache", "hermes"), ("share", "hermes"), ("local", "hermes")}
            for pair in zip(parts, parts[1:])
        ) or (path.name.casefold() in {".config", ".local", ".cache", "library", "appdata"}):
            raise ValueError(f"refusing to remove a protected location: {path}")

    entry = home.absolute()
    check_location(entry)
    if entry.is_symlink() or is_junction(entry):
        raise ValueError(f"refusing to follow a linked HGNULL_HOME: {entry}")
    root = profile_layout_root(entry)
    if entry != root and any(p.is_symlink() or is_junction(p) for p in (entry.parent, root)):
        raise ValueError(f"refusing to follow a linked profile root: {root}")
    resolved_home = entry.resolve()
    check_location(resolved_home)
    if resolved_home == Path(resolved_home.anchor) or Path.home().resolve().is_relative_to(resolved_home):
        raise ValueError(f"refusing to remove {resolved_home}: it is a filesystem root or contains your home folder")
    if resolved_home.is_relative_to(project.resolve()):
        raise ValueError(f"refusing to remove {resolved_home}: it is inside the installation directory")
    if (resolved_home / ".git").exists() or (resolved_home / ".git").is_symlink():
        raise ValueError(f"refusing to remove a source checkout: {resolved_home}")
    return resolved_home


def guard_data_removal_home(home: Path, project: Path) -> Path:
    """Return the canonical home, or refuse a home whose removal reaches data hgnull does not own.

    Every uninstall entry point runs this before its first step: on top of
    :func:`_refuse_foreign_location` it refuses a path that is not a directory, and a
    directory holding no marker file with hgnull's own content. :func:`plan_data_removal`
    applies only the location rule, so a caller that already vetted the home can plan any
    directory under it.
    """
    resolved_home = _refuse_foreign_location(home, project)
    if resolved_home.exists() and not resolved_home.is_dir():
        raise ValueError(f"refusing to remove {resolved_home}: it is a file, not a hgnull home directory")
    # Writer coordination opens these files in append mode before a wipe.
    # No lock, ledger, or checkpoint path may redirect it to a different profile.
    for name in (
        "runtime", "runtime/active_sessions.lock", "runtime/active_sessions.json",
        "gateway.lock", "gateway.sock", "gateway.sock.path", "gateway.pid",
        "checkpoints", ".checkpoints.lock", ".backup.lock",
        "cron", "cron/.tick.lock", "cron/executions.db", "spawn-ledger.json",
    ):
        entry = resolved_home / name
        if entry.is_symlink() or is_junction(entry):
            raise ValueError(f"refusing to use a linked profile resource: {entry}")
    if resolved_home.is_dir() and _hermes_marker(resolved_home) is None:
        raise ValueError(
            f"refusing to remove {resolved_home}: it has no hgnull config.yaml, state.db or auth.json, "
            "so it is not a hgnull home"
        )
    return resolved_home


def guard_whole_home_removal(home: Path, project: Path) -> Path:
    """:func:`guard_data_removal_home` for a wipe of the whole tree, which also refuses a home
    that is itself a link or junction: its target is a directory the user placed elsewhere,
    and ``rmtree`` refuses links, so the wipe would fail only after the code was gone.
    """
    root = guard_data_removal_home(home, project)
    if project.resolve().is_relative_to(root):
        raise ValueError("the profile contains this checkout; use hgnull uninstall --data to preserve it")
    for checkout in root.iterdir() if root.is_dir() else ():
        if checkout.name == "profiles" or checkout.is_symlink() or is_junction(checkout):
            continue
        if checkout.is_dir() and (checkout / ".git").exists():
            raise ValueError("the profile contains a checkout; move it before removing the whole profile")
    return root


def plan_data_removal(home: Path, project: Path, userdata: Path | None = None) -> DataRemovalPlan:
    from hermes_constants import get_default_hermes_root
    from hermes_cli.home_data_layout import PROVIDER_PLUGIN_SNAPSHOT_PARTS
    from pm.environments import base_venv, installs_root, store_root
    from hermes_cli.steward import is_bundled_payload
    from agent.checkpoints.pruning import store_lock_path

    home = _refuse_foreign_location(home, project)
    machine = get_default_hermes_root(home=home).resolve()
    protected = {
        project.resolve(), base_venv(project).resolve(), store_root(project).resolve(),
        installs_root().resolve(), machine / "tools", machine / "bin", machine / "cache",
        machine / "spawn-ledger.json", machine / "spawn-ledger.json.lock", home / "gateway.lock", home / ".backup.lock",
        machine.joinpath(*PROVIDER_PLUGIN_SNAPSHOT_PARTS),  # live processes import from these; reclaimed on start
        home / "runtime" / "active_sessions.lock", home / "cron" / ".tick.lock",
        store_lock_path(home / "checkpoints"), home / _DATA_REMOVED_RECORD,
    }
    if home == machine:
        protected.add(machine / "profiles")
    if is_bundled_payload(project):
        from hermes_cli.bundled_app import NotBundledApp, resolve_bundle_layout

        try:
            protected.add(resolve_bundle_layout(project).app_root)
        except NotBundledApp as exc:
            raise ValueError(str(exc)) from exc
    # The canonical source installation may coexist with the invoking package.
    for canonical in (home / "hermes-agent", home / "hgnull"):
        if not canonical.is_symlink() and not is_junction(canonical) and (canonical / "hermes_cli" / "__init__.py").is_file():
            protected.add(canonical)
    remove: list[Path] = []
    keep: set[Path] = set()

    def visit(path: Path) -> None:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return
        if any(path.is_relative_to(root) for root in protected):
            keep.add(path)
        elif path.is_symlink() or is_junction(path):
            remove.append(path)  # Remove the directory entry, never its target.
        elif stat.S_ISDIR(mode) and (path / ".git").exists():
            keep.add(path)
        elif any(root.is_relative_to(path) for root in protected):
            if stat.S_ISDIR(mode):
                for child in sorted(path.iterdir()):
                    visit(child)
            else:
                keep.add(path)
        else:
            remove.append(path)

    if home.is_dir():
        for child in sorted(home.iterdir()):
            visit(child)
    if userdata is not None and userdata.absolute() != home / "desktop-window":
        raise ValueError("desktop state must be the active profile's desktop-window file")
    return DataRemovalPlan(home, tuple(remove), tuple(sorted(keep)))


def remove_data(plan: DataRemovalPlan) -> tuple[list[Path], list[tuple[Path, str]]]:
    import shutil

    removed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    for path in plan.remove:
        try:
            if path.parent.resolve() != path.parent:
                raise OSError("parent directory changed after confirmation; refusing to follow a link")
            mode = path.lstat().st_mode
            if path.is_symlink() or not stat.S_ISDIR(mode):
                path.unlink()
            elif is_junction(path):
                path.rmdir()
            else:
                shutil.rmtree(path)
            removed.append(path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            failed.append((path, str(exc)))
    record = plan.home / _DATA_REMOVED_RECORD
    try:
        if plan.home.resolve() != plan.home:
            raise OSError("profile changed during removal")
        # Never truncate an existing file through a symlink or hard link.
        record.unlink(missing_ok=True)
        with record.open("x", encoding="utf-8") as handle:
            handle.write("hgnull removed this profile's data.\n")
    except OSError as exc:
        failed.append((record, f"could not record that this is a hgnull home: {exc}"))
    return removed, failed
