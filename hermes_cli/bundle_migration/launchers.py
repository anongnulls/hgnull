"""Launcher/shim, active-gateway, GUI-leftover, and checkout discovery for bundle migration."""

from __future__ import annotations

from contextlib import suppress
import os
from pathlib import Path
import re
import subprocess
import sys

from hermes_cli.bundle_migration._paths import (
    _argv_references_source,
    _extract_path_candidates,
    _is_bundle_path_text,
    _norm_path_key,
    _paths_overlap,
    _profile_homes,
    _text_references_source,
)
from hermes_cli.bundle_migration.models import GATEWAY_SERVICE_KINDS, SourceServiceRef
import hermes_cli.dashboard_procs as _dashboard_procs

_SYS_PATH_INSERT_RE = re.compile(r"""sys\.path\.insert\(\s*0\s*,\s*(['"])(.*?)\1\s*\)""")
_EXEC_BIN_RE = re.compile(r"""(?:^|\s)(['"]?)([^'"\s]+?)/\.hermes/bin/hermes(?:-acp)?\1(?:\s|$)""")
_VENV_BIN_RE = re.compile(r"""(?:^|\s)(['"]?)([^'"\s]+?)/\.?venv/(?:bin|Scripts)/[^\s'"]+\1""")
_WIN_PATH_RE = re.compile(r"""([A-Za-z]:\\[^"'\r\n]+?)(?:\\\.?venv\\|\\\.hermes\\bin\\|\\hermes_cli\\)""", re.IGNORECASE)


def _extract_source_root_from_text(text: str, hermes_home: Path) -> Path | None:
    """Infer a source checkout root from a wrapper script, launcher, or service definition."""
    if not text or _is_bundle_path_text(text):
        return None
    for match in _SYS_PATH_INSERT_RE.finditer(text):
        raw = match.group(2).replace("\\\\", "\\")
        if raw and not _is_bundle_path_text(raw):
            return Path(raw)
    for token in _extract_path_candidates(text):
        root = _extract_source_root_from_path_token(token, hermes_home)
        if root is not None:
            return root
    for pattern in (_EXEC_BIN_RE, _VENV_BIN_RE):
        match = pattern.search(text)
        if match and not _is_bundle_path_text(match.group(2)):
            return Path(match.group(2))
    win_match = _WIN_PATH_RE.search(text)
    if win_match and not _is_bundle_path_text(win_match.group(1)):
        return Path(win_match.group(1))
    installs_match = re.search(r"installs[/\\]([0-9a-f]{16})[/\\]", text, re.IGNORECASE)
    if installs_match:
        marker = hermes_home / "installs" / installs_match.group(1) / "inputs" / ".project-root"
        if marker.is_file():
            try:
                recorded = marker.read_text(encoding="utf-8-sig").strip()
                if recorded and not _is_bundle_path_text(recorded):
                    return Path(recorded)
            except (OSError, UnicodeError):
                return None
    return None


def _source_root_from_distlib_exe(exe_path: Path, hermes_home: Path) -> Path | None:
    from zipfile import BadZipFile, ZipFile

    try:
        with ZipFile(exe_path) as archive:
            if "__main__.py" not in archive.namelist():
                return None
            script = archive.read("__main__.py").decode("utf-8", errors="replace")
    except (BadZipFile, OSError, KeyError):
        return None
    return _extract_source_root_from_text(script, hermes_home)


def _source_root_from_shim(shim: Path, hermes_home: Path) -> tuple[Path | None, bool]:
    """Return ``(referenced_root, is_dangling_source_shim)`` for a CLI shim file or symlink."""
    if not (shim.exists() or shim.is_symlink()):
        return None, False
    if shim.is_symlink():
        try:
            raw_target = os.readlink(shim)
        except OSError:
            return None, False
        target = Path(raw_target)
        if not target.is_absolute():
            target = shim.parent / target
        if _is_bundle_path_text(str(target)):
            return None, False
        resolved_exists = shim.exists()
        for parent in (target, *target.parents):
            if parent.name in {"venv", ".venv", ".hermes"} and parent.parent != parent:
                candidate = parent.parent
                return candidate, not resolved_exists
        if target.name == "hermes" and target.parent.name == "bin":
            return target.parent.parent, not resolved_exists
        return None, False

    if not shim.is_file():
        return None, False
    suffix = shim.suffix.lower()
    if suffix in {".exe", ".cmd"}:
        from hermes_cli._launchers import _launcher_checkout, _launcher_python

        checkout = _launcher_checkout(shim)
        if checkout is not None:
            if _is_bundle_path_text(str(checkout)):
                return None, False
            return checkout, not checkout.is_dir()

        if suffix == ".exe":
            py = _launcher_python(shim)
            if py is None or _is_bundle_path_text(str(py)):
                return None, False
            root_from_zip = _source_root_from_distlib_exe(shim, hermes_home)
            if root_from_zip is not None:
                return root_from_zip, not root_from_zip.is_dir()
            for parent in py.parents:
                if parent.name in {"venv", ".venv"}:
                    return parent.parent, not parent.parent.is_dir()
            return None, False

    try:
        text = shim.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None, False
    root = _extract_source_root_from_text(text, hermes_home)
    if root is not None:
        return root, not root.is_dir()
    return None, False


def is_valid_source_checkout(
    candidate: Path,
    *,
    hermes_home: Path,
    running_bundle_root: Path | None = None,
) -> bool:
    """True only when *candidate* is a real hgnull git checkout distinct from the running bundle."""
    import json
    from hermes_cli.uninstall import get_project_root
    from pm.filesystem import is_junction

    try:
        # Never mistake a checkout that shares Python import names for this application.
        if candidate.is_symlink() or is_junction(candidate):
            return False
        resolved = candidate.resolve()
        if _paths_overlap(resolved, get_project_root()):
            return False
        if not resolved.is_relative_to(hermes_home.resolve()):
            return False
        if any(part in {"profiles", "sessions", "skills"} for part in resolved.relative_to(hermes_home.resolve()).parts):
            return False
        marker = resolved / "gnull-contract.json"
        if marker.is_symlink() or not marker.is_file():
            return False
        contract = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(contract, dict) or contract.get("name") != "hgnull" or contract.get("envPrefix") != "HGNULL":
            return False
    except (OSError, ValueError, RuntimeError):
        return False
    if not resolved.is_dir():
        return False
    if resolved == Path(resolved.anchor):
        return False
    home_dir = Path.home().resolve()
    if resolved == home_dir or home_dir.is_relative_to(resolved):
        return False
    if resolved == hermes_home.resolve() or hermes_home.resolve().is_relative_to(resolved):
        return False
    if running_bundle_root is not None and _paths_overlap(resolved, running_bundle_root):
        return False
    if _is_bundle_path_text(str(resolved)):
        return False

    from hermes_cli.steward import sealed_steward

    if sealed_steward(resolved) is not None:
        return False
    if not (resolved / ".git").exists():
        return False
    return (resolved / "hermes_cli" / "__init__.py").is_file() or (resolved / "hermes_cli" / "main.py").is_file()


try:
    import psutil as _psutil

    _PID_LOOKUP_ERRORS: tuple[type[BaseException], ...] = (OSError, _psutil.Error)
except ImportError:
    _psutil = None
    _PID_LOOKUP_ERRORS = (OSError,)


def _process_argv(pid: int, platform: str) -> list[str]:
    """Return exact argv elements when the OS exposes them (Linux `/proc`, psutil on macOS/Windows)."""
    if platform == "linux":
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            return [part.decode("utf-8", errors="replace") for part in raw.split(b"\0") if part]
        except OSError:
            return []
    if _psutil is not None:
        try:
            return list(_psutil.Process(pid).cmdline())
        except _PID_LOOKUP_ERRORS:
            return []
    return []


def _process_cmdline(pid: int, platform: str) -> str:
    if platform == "linux":
        parts = _process_argv(pid, platform)
        if not parts:
            return ""
        # Quote arguments containing whitespace so callers preserve exact argv boundaries.
        return " ".join(f'"{p}"' if any(ch.isspace() for ch in p) else p for p in parts)
    if platform == "darwin":
        try:
            proc = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5.0,
                check=False,
            )
            return (proc.stdout or "").strip() if proc.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    try:
        from gateway.status import _read_process_cmdline

        return _read_process_cmdline(pid) or ""
    except (ImportError, OSError):
        return ""


def _process_matches_source(pid: int, source_root: Path, hermes_home: Path, platform: str) -> bool:
    argv = _process_argv(pid, platform)
    if argv:
        return _argv_references_source(argv, source_root, hermes_home, platform=platform)
    cmd = _process_cmdline(pid, platform)
    return _text_references_source(cmd, source_root, hermes_home, platform=platform)


def _extract_source_root_from_path_token(token: str, hermes_home: Path) -> Path | None:
    """Extract a source checkout root from an intact path token without splitting on spaces."""
    raw = token.strip().strip('"').strip("'")
    if not raw or _is_bundle_path_text(raw):
        return None
    norm = raw.replace("\\", "/")
    norm_lower = norm.lower()
    for marker in ("/.venv/bin/", "/venv/bin/", "/.venv/scripts/", "/venv/scripts/", "/.venv/", "/venv/"):
        idx = norm_lower.find(marker)
        if idx > 0:
            candidate = raw[:idx]
            if _is_absolute_target_path(candidate, "win32") or _is_absolute_target_path(candidate, "linux"):
                return Path(candidate)
    for marker in ("/.hermes/bin/hermes", "/hermes_cli/"):
        idx = norm_lower.find(marker)
        if idx > 0:
            candidate = raw[:idx]
            if _is_absolute_target_path(candidate, "win32") or _is_absolute_target_path(candidate, "linux"):
                return Path(candidate)
    installs_match = re.search(r"installs[/\\]([0-9a-f]{16})[/\\]", raw, re.IGNORECASE)
    if installs_match:
        marker_file = hermes_home / "installs" / installs_match.group(1) / "inputs" / ".project-root"
        if marker_file.is_file():
            try:
                recorded = marker_file.read_text(encoding="utf-8-sig").strip()
                if recorded and not _is_bundle_path_text(recorded):
                    return Path(recorded)
            except (OSError, UnicodeError):
                return None
    return None


def _extract_source_root_from_argv(argv: list[str], hermes_home: Path) -> Path | None:
    """Extract a source checkout root from exact process/launcher argv tokens preserving spaces."""
    if not argv or any(_is_bundle_path_text(arg) for arg in argv):
        return None
    for arg in argv:
        if not arg:
            continue
        root = _extract_source_root_from_path_token(arg, hermes_home)
        if root is not None:
            return root
        if "=" in arg:
            _, _, rhs = arg.partition("=")
            if rhs:
                root = _extract_source_root_from_path_token(rhs, hermes_home)
                if root is not None:
                    return root
        for match in _SYS_PATH_INSERT_RE.finditer(arg):
            raw = match.group(2).replace("\\\\", "\\")
            if raw and not _is_bundle_path_text(raw):
                return Path(raw)
    return None


def _source_root_from_active_gateways(hermes_home: Path, platform: str) -> tuple[Path | None, list[int]]:
    """Probe active gateway control sockets and PIDs to find a running source-checkout gateway."""
    from hermes_cli.gateway_runtime_discovery import DiscoveryError, query_identify

    found_root: Path | None = None
    pids: list[int] = []
    homes, _ = _profile_homes(hermes_home)
    for _, home in homes:
        try:
            payload = query_identify(home, timeout=1.5)
        except (OSError, ValueError, TypeError, DiscoveryError):
            continue
        pid = payload.get("pid")
        if type(pid) is not int or pid <= 1:
            continue
        argv = _process_argv(pid, platform)
        root: Path | None
        if argv:
            root = _extract_source_root_from_argv(argv, hermes_home)
        else:
            cmd = _process_cmdline(pid, platform)
            if not cmd or _is_bundle_path_text(cmd):
                continue
            root = _extract_source_root_from_text(cmd, hermes_home)
        if root is not None:
            pids.append(pid)
            if found_root is None:
                found_root = root
    return found_root, sorted(set(pids))


def find_source_cli_shims(
    source_root: Path,
    hermes_home: Path,
    *,
    platform: str | None = None,
) -> list[Path]:
    """Only links in the installer destination, targeting the requested checkout."""
    from hermes_cli.uninstall import managed_cli_links

    return managed_cli_links(source_root)


def find_source_gui_leftovers(
    source_root: Path,
    hermes_home: Path,
    *,
    running_app_path: Path | None = None,
    platform: str | None = None,
    mac_applications_dirs: tuple[Path, ...] | None = None,
) -> list[Path]:
    """Only app copies verified against the requested checkout."""
    from hermes_cli.gui_uninstall import packaged_gui_app_paths

    return [app for app in packaged_gui_app_paths(source_root)
            if running_app_path is None or not _paths_overlap(app, running_app_path)]


def find_stale_install_keys(source_root: Path, hermes_home: Path) -> list[str]:
    """Keys under ``update.installs`` in root ``config.yaml`` pointing at *source_root*."""
    try:
        from hermes_cli.config_backend import local_file_layer
        from pm.environments import install_key

        config_path = hermes_home / "config.yaml"
        if config_path.is_symlink():
            return []
        backend, _ = local_file_layer(config_path)
        if not backend.exists(hermes_home):
            return []
        cfg = backend.read_user_doc(hermes_home)
    except (OSError, ValueError, ImportError):
        return []
    installs = (cfg.get("update") or {}).get("installs") if isinstance(cfg, dict) else None
    if not isinstance(installs, dict):
        return []
    target_key = install_key(source_root)
    target_norm = _norm_path_key(source_root)
    matches: list[str] = []
    for sha16, rec in installs.items():
        if sha16 == target_key:
            matches.append(sha16)
            continue
        rec_path = rec.get("path") if isinstance(rec, dict) else None
        if isinstance(rec_path, str) and rec_path and _norm_path_key(Path(rec_path)) == target_norm:
            matches.append(sha16)
    return matches


_ARGV_HERMES_HOME_RE = re.compile(r"^HGNULL_HOME=(.+)$", re.IGNORECASE)
_WIN_ABS_TARGET_PATH_RE = re.compile(r"^(?:[A-Za-z]:[/\\]|(?:\\\\|//)[^/\\\s]+[/\\])")


def _is_absolute_target_path(raw: str, platform: str) -> bool:
    """True when *raw* is an absolute path for *platform* independent of the inspector's HOME/drive."""
    if platform == "win32":
        return bool(_WIN_ABS_TARGET_PATH_RE.match(raw))
    return raw.startswith("/")


def _linux_pid_hermes_home(pid: int) -> Path | None:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    home_val: str | None = None
    for entry in raw.split(b"\0"):
        if entry.startswith(b"HGNULL_HOME="):
            val = entry[len(b"HGNULL_HOME=") :].decode("utf-8", errors="replace").strip()
            if val and _is_absolute_target_path(val, "linux"):
                return Path(val)
            return None
        elif entry.startswith(b"HOME="):
            val = entry[len(b"HOME=") :].decode("utf-8", errors="replace").strip()
            if val and _is_absolute_target_path(val, "linux"):
                home_val = val
    return Path(home_val) / ".hermes" if home_val else None


def _argv_hermes_home(argv: list[str], platform: str) -> Path | None:
    """Extract the last absolute ``HGNULL_HOME=...`` from discrete *argv* tokens (never flattened strings)."""
    matches: list[str] = []
    for tok in argv:
        m = _ARGV_HERMES_HOME_RE.match(tok)
        if not m:
            continue
        raw = m.group(1).strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
            raw = raw[1:-1]
        matches.append(raw.rstrip("/\\"))
    if not matches:
        return None
    val = matches[-1]
    if not val or not _is_absolute_target_path(val, platform):
        return None
    return Path(val)


def _lexical_path_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def _pid_hermes_home(pid: int, argv: list[str], platform: str) -> Path | None:
    """Resolve a live gateway PID's owning HGNULL_HOME across platforms, or None if unverifiable."""
    with suppress(*_PID_LOOKUP_ERRORS):
        resolved = _dashboard_procs._hermes_home_for_pid(pid, require_launch_identity=True)
        if resolved and _is_absolute_target_path(resolved, platform):
            return Path(resolved)
    if platform == "linux":
        proc_home = _linux_pid_hermes_home(pid)
        if proc_home is not None:
            return proc_home
    return _argv_hermes_home(argv, platform)


def _dangling_roots_by_home(
    hermes_home: Path,
    dangling_services: tuple[SourceServiceRef, ...] | list[SourceServiceRef],
) -> tuple[list[tuple[str, Path]], dict[str, list[Path]]]:
    """Return affected ``(profile, home)`` pairs and each home's own missing checkout roots."""
    gateways = [s for s in dangling_services if s.kind in GATEWAY_SERVICE_KINDS]
    if not gateways:
        return [], {}
    homes, _ = _profile_homes(hermes_home)
    matched_homes: list[tuple[str, Path]] = []
    roots_by_home: dict[str, list[Path]] = {}
    seen_homes: set[str] = set()
    for svc in gateways:
        svc_home_key = _norm_path_key(Path(svc.hermes_home)) if svc.hermes_home else None
        for profile, home in homes:
            norm_key = _norm_path_key(home)
            lex_key = _lexical_path_key(home)
            if (svc_home_key is not None and norm_key == svc_home_key) or (
                svc_home_key is None and svc.profile == profile
            ):
                if norm_key not in seen_homes:
                    seen_homes.add(norm_key)
                    matched_homes.append((profile, home))
                if svc.source_root:
                    root = Path(svc.source_root)
                    for key in (norm_key, lex_key):
                        bucket = roots_by_home.setdefault(key, [])
                        if root not in bucket:
                            bucket.append(root)
                break
    return matched_homes, roots_by_home


def _verified_pid_for_home_fallback(home: Path) -> int | None:
    """Read a start-time- and identity-verified live gateway PID from *home*'s JSON pid/state files."""
    with suppress(ImportError, OSError, ValueError, TypeError):
        from gateway.status import live_gateway_pid_for_home

        pid = live_gateway_pid_for_home(home)
        return pid if type(pid) is int and pid > 1 else None
    return None


def _pid_is_bundled(pid: int, argv: list[str], cmd: str, running_bundle_root: Path | None, hermes_home: Path, plat: str) -> bool:
    if argv:
        if any(_is_bundle_path_text(arg) for arg in argv):
            return True
        if running_bundle_root is not None and _argv_references_source(
            argv, running_bundle_root, hermes_home, platform=plat
        ):
            return True
        return False
    if not cmd:
        return False
    if _is_bundle_path_text(cmd):
        return True
    return running_bundle_root is not None and _text_references_source(
        cmd, running_bundle_root, hermes_home, platform=plat
    )


def _pid_matches_any_missing_root(
    pid: int,
    missing_roots: list[Path],
    hermes_home: Path,
    plat: str,
) -> bool:
    return any(_process_matches_source(pid, root, hermes_home, plat) for root in missing_roots)


def capture_pid_start_times(pids: tuple[int, ...] | list[int]) -> tuple[tuple[int, float | None], ...]:
    """Snapshot OS process start times at discovery so later termination refuses recycled PIDs."""
    if not pids:
        return ()
    from gateway.status import get_process_start_time

    return tuple((pid, get_process_start_time(pid)) for pid in pids)


def find_surviving_dangling_gateway_targets(
    hermes_home: Path,
    *,
    dangling_services: tuple[SourceServiceRef, ...] | list[SourceServiceRef] = (),
    running_bundle_root: Path | None = None,
    platform: str | None = None,
) -> dict[int, tuple[Path, ...]]:
    """Map surviving dangling-gateway PIDs to the missing checkout roots recorded for their own home."""
    from hermes_cli.gateway_runtime_discovery import DiscoveryError, query_identify

    plat = platform or sys.platform
    target_homes, roots_by_home = _dangling_roots_by_home(hermes_home, dangling_services)
    if not target_homes:
        return {}

    matched: dict[int, list[Path]] = {}

    def _record(pid: int, roots: list[Path]) -> None:
        bucket = matched.setdefault(pid, [])
        for root in roots:
            if root not in bucket:
                bucket.append(root)

    for _, home in target_homes:
        home_keys = {_norm_path_key(home), _lexical_path_key(home)}
        home_roots = roots_by_home.get(_norm_path_key(home), [])
        identified_pid: int | None = None
        try:
            payload = query_identify(home, timeout=1.5)
            raw_pid = payload.get("pid")
            if type(raw_pid) is int and raw_pid > 1:
                identified_pid = raw_pid
        except (OSError, ValueError, TypeError, DiscoveryError):
            # Socket timed out or unavailable: verify gateway.pid / gateway_state.json via gateway.status.
            identified_pid = _verified_pid_for_home_fallback(home)

        if identified_pid is None:
            continue
        argv = _process_argv(identified_pid, plat)
        cmd = "" if argv else _process_cmdline(identified_pid, plat)
        if _pid_is_bundled(identified_pid, argv, cmd, running_bundle_root, hermes_home, plat):
            continue
        proc_home = _pid_hermes_home(identified_pid, argv, plat)
        if proc_home is not None and (
            _lexical_path_key(proc_home) not in home_keys and _norm_path_key(proc_home) not in home_keys
        ):
            continue
        if not argv and not cmd:
            # Unreadable cmdline on a live PID serving this dangling home: retain ONLY this home's roots.
            _record(identified_pid, home_roots)
            continue
        if home_roots and not _pid_matches_any_missing_root(identified_pid, home_roots, hermes_home, plat):
            continue
        _record(identified_pid, home_roots)

    if roots_by_home:
        all_missing_roots = list(dict.fromkeys(r for roots in roots_by_home.values() for r in roots))
        with suppress(ImportError, OSError):
            from hermes_cli.gateway import find_gateway_pids

            for pid in find_gateway_pids(all_profiles=True):
                if not _pid_matches_any_missing_root(pid, all_missing_roots, hermes_home, plat):
                    continue
                proc_home = _pid_hermes_home(pid, _process_argv(pid, plat), plat)
                if proc_home is None:
                    continue
                pid_roots = roots_by_home.get(_lexical_path_key(proc_home)) or roots_by_home.get(
                    _norm_path_key(proc_home)
                )
                if not pid_roots:
                    continue
                if _pid_matches_any_missing_root(pid, pid_roots, hermes_home, plat):
                    _record(pid, pid_roots)
    return {pid: tuple(matched[pid]) for pid in sorted(matched)}


def find_surviving_dangling_gateway_pids(
    hermes_home: Path,
    *,
    dangling_services: tuple[SourceServiceRef, ...] | list[SourceServiceRef] = (),
    running_bundle_root: Path | None = None,
    platform: str | None = None,
) -> list[int]:
    """PIDs of live source gateways attributable to *dangling_services* whose checkout is gone."""
    return list(
        find_surviving_dangling_gateway_targets(
            hermes_home,
            dangling_services=dangling_services,
            running_bundle_root=running_bundle_root,
            platform=platform,
        )
    )


def find_running_source_gateway_pids(
    source_root: Path,
    hermes_home: Path,
    *,
    platform: str | None = None,
) -> list[int]:
    """PIDs of live gateway processes running from *source_root* for *hermes_home* only."""
    plat = platform or sys.platform
    # Only the active home's authenticated control endpoint can nominate
    # a process. Do not search the host's process table for similar names.
    from hermes_cli.data_cleanup_holders import manual_gateway_identity

    identity = manual_gateway_identity(hermes_home)
    if identity is None:
        return []
    pid = identity.get("pid")
    if type(pid) is not int or pid <= 1 or identity.get("served_profiles"):
        raise RuntimeError("Cannot establish exclusive ownership of the source gateway")
    return [pid] if _process_matches_source(pid, source_root, hermes_home, plat) else []


def collect_live_work_units(
    hermes_home: Path,
    *,
    profiles: set[str] | frozenset[str] | None = None,
) -> list[str]:
    """Human-readable descriptions of active turns/work on gateways serving *hermes_home*."""
    from hermes_cli.gateway_lifecycle_guards import live_work
    from hermes_cli.update_cmd_drain_report import describe_active_work_unit

    descriptions: list[str] = []
    homes, _ = _profile_homes(hermes_home)
    for profile, home in homes:
        if profiles is not None and profile not in profiles:
            continue
        work = live_work(home)
        if not work:
            continue
        units = [u for u in work.get("active_work") or [] if isinstance(u, dict)]
        count = max(len(units), int(work.get("active_agents") or 0))
        if not count:
            continue
        prefix = f"[{profile}] " if profile != "default" else ""
        if units:
            descriptions.extend(f"{prefix}{describe_active_work_unit(u, home)}" for u in units)
        else:
            descriptions.append(f"{prefix}{count} active agent run(s)")
    return descriptions
