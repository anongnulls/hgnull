"""Filesystem layout shared by the browser tool and its subprocesses."""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path


def profile_home(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    root = env.get("HGNULL_HOME") or Path(env.get("HOME") or Path.home()) / ".hgnull"
    return Path(root).expanduser().resolve()


def profile_path(root: Path, *parts: str) -> Path:
    """Resolve a profile-owned path before creating anything below it."""
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        raise OSError("Browser storage must remain inside the active profile")
    return path


def home_dir(env: Mapping[str, str] | None = None) -> Path:
    return profile_path(profile_home(env), "browser-harness")


def override(key: str, env: Mapping[str, str] | None = None) -> Path | None:
    """Accept an explicit subdirectory only within the selected profile."""
    env = os.environ if env is None else env
    if raw := env.get(key):
        path = Path(raw).expanduser().resolve()
        if profile_home(env) in path.parents:
            return path
    return None


def runtime_override(env: Mapping[str, str] | None = None) -> Path | None:
    # Older callers supplied a single per-instance scratch directory.
    return override("BH_RUNTIME_DIR", env) or override("BH_TMP_DIR", env)


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def config_dir() -> Path:
    return ensure_private_dir(override("BH_CONFIG_DIR") or home_dir())


def inspect_marker() -> Path:
    """Marker recording that the harness opened a chrome://inspect tab."""
    return config_dir() / "inspect-opened"


def runtime_dir() -> Path:
    return ensure_private_dir(runtime_override() or profile_path(home_dir(), "runtime"))


def tmp_dir() -> Path:
    return ensure_private_dir(override("BH_TMP_DIR") or profile_path(home_dir(), "tmp"))


def workspace_dir() -> Path:
    return ensure_private_dir(override("BH_AGENT_WORKSPACE") or profile_path(home_dir(), "agent-workspace"))
