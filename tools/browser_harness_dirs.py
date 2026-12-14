"""Keep daemon discovery, cleanup and scratch files in the active profile."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional


HARNESS_DIR_KEYS = ("HGNULL_HOME", "BH_HOME", "BH_RUNTIME_DIR", "BH_RUNTIME_DIR_SHARED",
                    "BH_TMP_DIR", "BH_TMP_DIR_SHARED")


def daemon_identity(env: dict) -> tuple[str, ...]:
    """``(*HARNESS_DIR_KEYS values, BU_NAME)`` of the daemon a call with ``env`` drives."""
    return (*(env.get(k, "") for k in HARNESS_DIR_KEYS), env.get("BU_NAME", "default"))


def daemon_env(env: dict, identity: tuple[str, ...]) -> dict:
    """``env`` re-pointed at the daemon ``identity`` names (its own dirs and BU_NAME)."""
    *dirs, name = identity
    target = {k: v for k, v in env.items() if k not in HARNESS_DIR_KEYS}
    target.update((k, v) for k, v in zip(HARNESS_DIR_KEYS, dirs) if v)
    return {**target, "BU_NAME": name}


def harness_pid_file(env: dict, suffix: str = ".pid") -> Path:
    """Where the harness publishes the pid of the daemon a call with ``env`` drives
    (browser_harness ``_ipc``): ``<runtime dir>/bu-<BU_NAME>.pid``, or ``bu.pid`` in an isolated
    runtime dir that is not shared between names. ``suffix`` names its sibling endpoint files
    (``.sock`` on POSIX, ``.port`` on Windows)."""
    from browser_harness import paths

    isolated = paths.runtime_override(env)
    runtime = isolated or paths.profile_path(paths.home_dir(env), "runtime")
    shared = not isolated or env.get("BH_RUNTIME_DIR_SHARED") == "1"
    return runtime / (f"bu-{env.get('BU_NAME', 'default')}{suffix}" if shared else f"bu{suffix}")


def harness_current_target(env: dict, timeout: float = 2.0) -> Optional[str]:
    """The CDP ``targetId`` of the tab the daemon behind ``env`` is attached to (the harness's own
    ``current_tab`` IPC request), or None when no daemon answers. browser_vault fills prefer this tab:
    on a shared CDP browser the first same-origin tab can be another session's."""
    import json
    import socket

    token = None
    try:
        if sys.platform == "win32":  # loopback TCP + token from the port file
            record = json.loads(harness_pid_file(env, ".port").read_text(encoding="utf-8-sig"))
            token = record.get("token")
            conn = socket.create_connection(("127.0.0.1", int(record["port"])), timeout=timeout)
        else:
            from browser_harness import _unix
            conn = _unix.connect(harness_pid_file(env, ".sock"), timeout)
        with conn:
            conn.settimeout(timeout)
            req = {"meta": "current_tab", **({"token": token} if token else {})}
            conn.sendall((json.dumps(req) + "\n").encode())
            data = b""
            while not data.endswith(b"\n") and len(data) < 1 << 16:
                chunk = conn.recv(1 << 12)
                if not chunk:
                    break
                data += chunk
        reply = json.loads(data or b"{}")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    target = reply.get("targetId") if isinstance(reply, dict) else None
    return target if isinstance(target, str) and target else None


def namespace_harness_dirs(env: dict, tag: str) -> None:
    """Give profile ``tag`` (its home key) its own harness runtime and tmp dirs in the child ``env``."""
    from browser_harness import paths

    # A gateway child can serve a different profile from the parent process.
    # Discard inherited browser settings, including a previous task's workspace.
    for key in ("BH_CONFIG_DIR", "BROWSER_HARNESS_HOME", "BH_AGENT_WORKSPACE"):
        env.pop(key, None)
    if tag:
        env["HGNULL_HOME"] = tag
    root = paths.home_dir(env)
    env["BH_HOME"] = str(root)
    env["BH_RUNTIME_DIR"] = str(paths.profile_path(root, "runtime"))
    env["BH_TMP_DIR"] = str(paths.profile_path(root, "tmp"))
    env["BH_RUNTIME_DIR_SHARED"] = env["BH_TMP_DIR_SHARED"] = "1"
