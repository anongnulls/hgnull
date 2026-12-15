"""Hardened isolated macOS file keychain bootstrap for synthetic provider homes.

Provisions and unlocks ``<home>/Library/Keychains/isolated.keychain-db`` with a
``0600`` companion ``.keychain-pass`` file and ``com.apple.security.plist`` inside
``0700`` ``Library`` subdirectories so spawned external CLIs never touch the host
Login Keychain or trigger macOS "Keychain Not Found" prompts. Non-``login`` naming
avoids PAM unlock errors.
"""

from __future__ import annotations

from collections.abc import Sequence
import contextlib
from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from typing import Literal

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platforms
    fcntl = None  # type: ignore[assignment]

try:
    import pwd
except ImportError:  # pragma: no cover - non-POSIX platforms
    pwd = None  # type: ignore[assignment]

ISOLATED_MACOS_KEYCHAIN_FILENAME = "isolated.keychain-db"
ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME = ".keychain-pass"

_SECURITY_BINARY = "/usr/bin/security"
_KEYCHAIN_CACHE_TTL_SECONDS = 60.0
_KEYCHAIN_COMMAND_TIMEOUT_SECONDS = 5.0
_PASS_HEX_RE = re.compile(r"^[0-9a-f]{32,128}$")
_CONTROL_CHAR_RE = re.compile(r"[\r\n\0]")
_FORBIDDEN_ROOTS: tuple[str, ...] = (
    "/",
    "/System",
    "/Library",
    "/Users",
    "/private",
    "/var",
    "/tmp",
    "/etc",
    "/opt",
    "/usr",
)
# OS system trees that must never contain a synthetic provider home (exact or prefix match).
_FORBIDDEN_SYSTEM_PREFIXES_CF: tuple[str, ...] = tuple(
    p.casefold() for p in ("/System", "/Library", "/etc", "/private/etc", "/usr")
)
# Standard macOS root symlinks traversed by legitimate temp/scratch paths.
def _is_standard_macos_root_symlink(current_cf: str, link_real_cf: str) -> bool:
    if current_cf not in {"/var", "/tmp"}:
        return False
    try:
        if not stat.S_ISLNK(os.lstat(current_cf).st_mode):
            return False
        return _normalize_path_case(os.path.realpath(current_cf)) == link_real_cf
    except OSError:
        return False

_KeychainOpOutcome = Literal["ok", "auth_or_corrupt", "transient_error"]

_CACHE_LOCK = threading.Lock()
_CONFIGURED_KEYCHAINS: dict[str, float] = {}


@dataclass(frozen=True)
class IsolatedMacOsKeychainPaths:
    """Filesystem layout for an isolated macOS file keychain inside a synthetic ``HOME``."""

    library_dir: str
    keychains_dir: str
    preferences_dir: str
    keychain_path: str
    pass_file_path: str
    security_plist_path: str


def resolve_isolated_macos_keychain_paths(
    home_dir: str | os.PathLike[str],
) -> IsolatedMacOsKeychainPaths:
    """Return the Library/Keychains/Preferences paths under *home_dir*."""
    base = os.fspath(home_dir)
    library_dir = os.path.join(base, "Library")
    keychains_dir = os.path.join(library_dir, "Keychains")
    preferences_dir = os.path.join(library_dir, "Preferences")
    return IsolatedMacOsKeychainPaths(
        library_dir=library_dir,
        keychains_dir=keychains_dir,
        preferences_dir=preferences_dir,
        keychain_path=os.path.join(keychains_dir, ISOLATED_MACOS_KEYCHAIN_FILENAME),
        pass_file_path=os.path.join(keychains_dir, ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME),
        security_plist_path=os.path.join(preferences_dir, "com.apple.security.plist"),
    )


def reset_isolated_macos_keychain_cache() -> None:
    """Clear the in-memory keychain configuration cache."""
    with _CACHE_LOCK:
        _CONFIGURED_KEYCHAINS.clear()


def invalidate_isolated_macos_keychain_cache(
    home_dir: str | os.PathLike[str] | None,
) -> None:
    """Remove a single synthetic *home_dir* entry from the configuration cache."""
    if home_dir is None:
        return
    trimmed = os.fspath(home_dir).strip()
    if not trimmed:
        return
    canonical = _real_path_or_resolve(trimmed)
    keychain_path = resolve_isolated_macos_keychain_paths(canonical).keychain_path
    with _CACHE_LOCK:
        _CONFIGURED_KEYCHAINS.pop(keychain_path, None)


def _real_path_or_resolve(target: str) -> str:
    resolved = os.path.abspath(target)
    try:
        return os.path.realpath(resolved)
    except OSError:
        return resolved


def _normalize_path_case(value: str) -> str:
    # macOS APFS is case-insensitive by default and os.path.realpath / os.path.normcase preserve input casing.
    return value.casefold()


def _stat_inode_key(target_path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(target_path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _path_exists_nofollow(target_path: str) -> bool:
    try:
        st = os.lstat(target_path)
        return not stat.S_ISLNK(st.st_mode)
    except OSError:
        return False


def _is_regular_file_nofollow(target_path: str) -> bool:
    try:
        st = os.lstat(target_path)
        return not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode)
    except OSError:
        return False


def _matches_forbidden_system_prefix(path_cf: str) -> bool:
    for prefix in _FORBIDDEN_SYSTEM_PREFIXES_CF:
        if path_cf == prefix or path_cf.startswith(prefix + os.sep):
            return True
    return False


def _collect_forbidden_host_homes() -> tuple[frozenset[str], frozenset[tuple[int, int]]]:
    paths: set[str] = set()
    inodes: set[tuple[int, int]] = set()
    candidates: list[str | None] = list(_FORBIDDEN_ROOTS)
    with contextlib.suppress(Exception):
        candidates.append(os.path.expanduser("~"))
    with contextlib.suppress(Exception):
        candidates.append(str(Path.home()))
    if pwd is not None and hasattr(os, "getuid"):
        with contextlib.suppress(Exception):
            candidates.append(pwd.getpwuid(os.getuid()).pw_dir)
    with contextlib.suppress(Exception):
        candidates.append(os.environ.get("HOME"))

    for candidate in candidates:
        if not candidate:
            continue
        trimmed = candidate.strip()
        if not trimmed or trimmed == "~":
            continue
        resolved = os.path.abspath(trimmed)
        canonical = _real_path_or_resolve(resolved)
        paths.add(_normalize_path_case(resolved))
        paths.add(_normalize_path_case(canonical))
        inode = _stat_inode_key(canonical)
        if inode is not None:
            inodes.add(inode)
    return frozenset(paths), frozenset(inodes)


def _is_forbidden_target_home(candidate_path: str) -> bool:
    resolved = os.path.abspath(candidate_path)
    if os.path.dirname(resolved) == resolved:
        return True
    canonical = _real_path_or_resolve(resolved)
    if os.path.dirname(canonical) == canonical:
        return True
    resolved_cf = _normalize_path_case(resolved)
    canonical_cf = _normalize_path_case(canonical)
    if _matches_forbidden_system_prefix(resolved_cf) or _matches_forbidden_system_prefix(
        canonical_cf
    ):
        return True
    forbidden_paths, forbidden_inodes = _collect_forbidden_host_homes()
    if resolved_cf in forbidden_paths or canonical_cf in forbidden_paths:
        return True
    inode = _stat_inode_key(canonical)
    return inode is not None and inode in forbidden_inodes


def _has_unsafe_symlink_ancestor(target_path: str) -> bool:
    resolved = os.path.abspath(target_path)
    forbidden_paths, forbidden_inodes = _collect_forbidden_host_homes()
    drive, tail = os.path.splitdrive(resolved)
    root = drive + os.sep if tail.startswith(os.sep) else drive
    segments = [seg for seg in tail.split(os.sep) if seg]
    current = root
    for idx, segment in enumerate(segments):
        current = os.path.join(current, segment)
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            break
        except OSError:
            return True
        if stat.S_ISLNK(st.st_mode):
            # Reject if target itself is a symlink, or if an ancestor symlink redirects into a forbidden home/root.
            if idx == len(segments) - 1:
                return True
            link_real = _real_path_or_resolve(current)
            current_cf = _normalize_path_case(current)
            link_real_cf = _normalize_path_case(link_real)
            if _is_standard_macos_root_symlink(current_cf, link_real_cf):
                continue
            if link_real_cf in forbidden_paths or _matches_forbidden_system_prefix(link_real_cf):
                return True
            link_inode = _stat_inode_key(link_real)
            if link_inode is not None and link_inode in forbidden_inodes:
                return True
    return False


def _is_safe_path_inside_home(canonical_home: str, target_path: str) -> bool:
    try:
        relative = os.path.relpath(target_path, canonical_home)
    except ValueError:
        return False
    if (
        not relative
        or relative in {".", ".."}
        or relative.startswith(".." + os.sep)
        or os.path.isabs(relative)
    ):
        return False

    current = canonical_home
    for segment in relative.split(os.sep):
        current = os.path.join(current, segment)
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode):
            return False

    if os.path.lexists(target_path):
        if not _path_exists_nofollow(target_path):
            return False
        real_target = _real_path_or_resolve(target_path)
        prefix = canonical_home if canonical_home.endswith(os.sep) else canonical_home + os.sep
        if not _normalize_path_case(real_target).startswith(_normalize_path_case(prefix)):
            return False
    return True


def _fchmod_nofollow(target_path: str, mode: int, *, expect_directory: bool) -> bool:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | (getattr(os, "O_DIRECTORY", 0) if expect_directory else 0)
    )
    fd: int | None = None
    try:
        fd = os.open(target_path, flags)
        fst = os.fstat(fd)
        if expect_directory:
            if not stat.S_ISDIR(fst.st_mode):
                return False
        else:
            if not stat.S_ISREG(fst.st_mode):
                return False
        os.fchmod(fd, mode)
        return True
    except OSError:
        return False
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)


def _escape_security_interactive_arg(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _ensure_private_directory(canonical_home: str, directory: str) -> bool:
    if not _is_safe_path_inside_home(canonical_home, directory):
        return False
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        if not _is_safe_path_inside_home(canonical_home, directory):
            return False
        return _fchmod_nofollow(directory, 0o700, expect_directory=True)
    except OSError:
        return False


def _create_fresh_pass_file(canonical_home: str, pass_file_path: str) -> str | None:
    """Atomically create a complete 0600 ``.keychain-pass`` file via temp + fsync + link
    so concurrent readers never observe an empty or half-written file."""
    if not _is_safe_path_inside_home(canonical_home, pass_file_path):
        return None
    candidate = secrets.token_hex(32)
    tmp_path = f"{pass_file_path}.tmp.{os.getpid()}.{secrets.token_hex(6)}"
    if not _is_safe_path_inside_home(canonical_home, tmp_path):
        return None
    flags = (
        os.O_CREAT
        | os.O_EXCL
        | os.O_WRONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd: int | None = None
    try:
        fd = os.open(tmp_path, flags, 0o600)
        os.fchmod(fd, 0o600)
        payload = f"{candidate}\n".encode("utf-8")
        written = 0
        while written < len(payload):
            chunk = os.write(fd, payload[written:])
            if chunk <= 0:
                return None
            written += chunk
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.link(tmp_path, pass_file_path)
        return candidate
    except OSError:
        return None
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)


def _read_existing_pass_file(canonical_home: str, pass_file_path: str) -> str | None:
    if not _is_safe_path_inside_home(canonical_home, pass_file_path):
        return None
    fd: int | None = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(pass_file_path, flags)
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return None
        raw = os.read(fd, 512)
        existing = raw.decode("utf-8").strip()
        if not _PASS_HEX_RE.fullmatch(existing):
            return None
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o600)
        return existing
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)


def _safe_unlink_inside_home(canonical_home: str, target_path: str) -> bool:
    if not _is_safe_path_inside_home(canonical_home, target_path):
        return False
    try:
        st = os.lstat(target_path)
        if stat.S_ISLNK(st.st_mode):
            return False
        os.unlink(target_path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


# Distinct security(1) unlock failure markers that indicate a genuinely wrong
# passphrase or corrupt keychain file rather than a transient/environmental failure
# (such as sandbox Mach IPC denial or securityd unavailability).
_KEYCHAIN_AUTH_OR_CORRUPT_EXIT_CODES = frozenset({44, 50, 51})
_KEYCHAIN_AUTH_OR_CORRUPT_STDERR_TOKENS = (
    "errsecauthfailed",
    "passphrase",
    "password",
    "-25293",
    "-25294",
    "-25295",
    "-25304",
    "not a valid keychain",
    "invalid keychain",
    "corrupt",
    "authorization failed",
    "user interaction is not allowed",
)


def _is_keychain_auth_or_corrupt_error(rc: int, stderr_text: str) -> bool:
    if rc in _KEYCHAIN_AUTH_OR_CORRUPT_EXIT_CODES:
        return True
    lower = (stderr_text or "").lower()
    return any(tok in lower for tok in _KEYCHAIN_AUTH_OR_CORRUPT_STDERR_TOKENS)


def _run_security_command(
    security_bin: str,
    args: Sequence[str],
    canonical_home: str,
    stdin_text: str | None = None,
) -> tuple[int | None, str]:
    """Run `/usr/bin/security` and return `(exit_status, stderr)`, or `(None, '')` on error."""
    kwargs: dict[str, object] = {
        "text": True,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.PIPE,
        "timeout": _KEYCHAIN_COMMAND_TIMEOUT_SECONDS,
        "env": {
            "PATH": "/usr/bin:/bin",
            "HOME": canonical_home,
        },
        "check": False,
    }
    if stdin_text is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = stdin_text

    ctx: contextlib.AbstractContextManager[object] = contextlib.nullcontext()
    try:
        import hgnull_hardening

        ctx = hgnull_hardening.allow_isolated_keychain_security()
    except Exception:
        pass

    try:
        with ctx:
            proc = subprocess.run([security_bin, *args], **kwargs)  # type: ignore[arg-type]
    except (OSError, subprocess.SubprocessError):
        return None, ""
    stderr_text = proc.stderr if isinstance(proc.stderr, str) else ""
    if proc.returncode < 0:
        return None, stderr_text
    return proc.returncode, stderr_text


def _unlock_and_configure_keychain(
    security_bin: str,
    canonical_home: str,
    paths: IsolatedMacOsKeychainPaths,
    passphrase: str,
    *,
    create_first: bool,
    skip_configure: bool,
) -> _KeychainOpOutcome:
    quoted_keychain = _escape_security_interactive_arg(paths.keychain_path)

    if create_first:
        create_rc, _create_err = _run_security_command(
            security_bin,
            ("-i",),
            canonical_home,
            f"create-keychain -p {passphrase} {quoted_keychain}\n",
        )
        # Treat concurrent create-keychain race as benign if the file now exists and is safe.
        if create_rc != 0 and (
            not _path_exists_nofollow(paths.keychain_path)
            or not _is_safe_path_inside_home(canonical_home, paths.keychain_path)
        ):
            return "transient_error"

    # Always unlock in its own single-command `-i` call so exit status 0 strictly proves unlock.
    unlock_rc, unlock_stderr = _run_security_command(
        security_bin,
        ("-i",),
        canonical_home,
        f"unlock-keychain -p {passphrase} {quoted_keychain}\n",
    )
    if unlock_rc is None:
        return "transient_error"
    if unlock_rc != 0:
        if _is_keychain_auth_or_corrupt_error(unlock_rc, unlock_stderr):
            return "auth_or_corrupt"
        return "transient_error"

    if not skip_configure:
        # Run each non-password configuration command directly so every exit code is checked.
        if (
            _run_security_command(
                security_bin,
                ("set-keychain-settings", paths.keychain_path),
                canonical_home,
            )[0]
            != 0
        ):
            return "transient_error"
        if (
            _run_security_command(
                security_bin,
                ("default-keychain", "-d", "user", "-s", paths.keychain_path),
                canonical_home,
            )[0]
            != 0
        ):
            return "transient_error"
        if (
            _run_security_command(
                security_bin,
                ("list-keychains", "-d", "user", "-s", paths.keychain_path),
                canonical_home,
            )[0]
            != 0
        ):
            return "transient_error"

    for file_path in (paths.keychain_path, paths.security_plist_path):
        if not _is_safe_path_inside_home(canonical_home, file_path):
            return "transient_error"
        _fchmod_nofollow(file_path, 0o600, expect_directory=False)

    if _is_regular_file_nofollow(paths.keychain_path) and _is_regular_file_nofollow(
        paths.security_plist_path
    ):
        return "ok"
    return "transient_error"


def ensure_isolated_macos_keychain(
    home_dir: str | os.PathLike[str] | None,
    *,
    platform: str | None = None,
    force_unlock: bool = False,
    create_home_dir: bool = False,
    security_binary: str = _SECURITY_BINARY,
) -> bool:
    """Provision and unlock an isolated macOS file keychain inside a synthetic ``HOME``.

    Creates ``<home_dir>/Library/Keychains/isolated.keychain-db``, a ``0600`` companion
    ``.keychain-pass`` file, and ``<home_dir>/Library/Preferences/com.apple.security.plist``
    inside ``0700`` directories. Returns ``True`` when the isolated keychain is ready,
    or ``False`` on non-macOS hosts, invalid/forbidden targets, symlink hazards, or errors.
    """
    host_platform = sys.platform
    target_platform = host_platform if platform is None else platform
    if target_platform != "darwin" or host_platform != "darwin":
        return False
    if home_dir is None:
        return False
    raw_home = os.fspath(home_dir)
    if not raw_home or not raw_home.strip() or _CONTROL_CHAR_RE.search(raw_home):
        return False
    if _is_forbidden_target_home(raw_home) or _has_unsafe_symlink_ancestor(raw_home):
        return False

    if create_home_dir and not os.path.lexists(raw_home):
        try:
            os.makedirs(raw_home, mode=0o700, exist_ok=True)
            if _has_unsafe_symlink_ancestor(raw_home):
                return False
            if not _fchmod_nofollow(raw_home, 0o700, expect_directory=True):
                return False
        except OSError:
            return False

    try:
        lst = os.lstat(raw_home)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISDIR(lst.st_mode):
            return False
        canonical_home = os.path.realpath(raw_home)
    except OSError:
        return False

    if _CONTROL_CHAR_RE.search(canonical_home) or _is_forbidden_target_home(canonical_home):
        return False

    paths = resolve_isolated_macos_keychain_paths(canonical_home)
    for path_to_check in (
        paths.library_dir,
        paths.keychains_dir,
        paths.preferences_dir,
        paths.keychain_path,
        paths.pass_file_path,
        paths.security_plist_path,
    ):
        if not _is_safe_path_inside_home(canonical_home, path_to_check):
            return False

    now = time.monotonic()
    with _CACHE_LOCK:
        cached_at = _CONFIGURED_KEYCHAINS.get(paths.keychain_path)
    files_present = (
        _is_regular_file_nofollow(paths.keychain_path)
        and _is_regular_file_nofollow(paths.security_plist_path)
        and _is_regular_file_nofollow(paths.pass_file_path)
    )
    cache_fresh = (
        cached_at is not None
        and (now - cached_at) < _KEYCHAIN_CACHE_TTL_SECONDS
        and files_present
    )
    if cache_fresh and not force_unlock:
        return True

    if (
        not _ensure_private_directory(canonical_home, paths.library_dir)
        or not _ensure_private_directory(canonical_home, paths.keychains_dir)
        or not _ensure_private_directory(canonical_home, paths.preferences_dir)
    ):
        return False

    lock_path = os.path.join(paths.keychains_dir, ".keychain-lock")
    if not _is_safe_path_inside_home(canonical_home, lock_path):
        return False
    lock_fd: int | None = None
    if fcntl is not None:
        try:
            lock_flags = (
                os.O_CREAT
                | os.O_RDWR
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0)
            )
            lock_fd = os.open(lock_path, lock_flags, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        except OSError:
            if lock_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(lock_fd)
            return False

    try:
        keychain_exists = _path_exists_nofollow(paths.keychain_path)
        passphrase = _read_existing_pass_file(canonical_home, paths.pass_file_path)

        # If keychain exists with a matching valid pass file, try unlocking (fast path skips configure if fresh).
        if keychain_exists and passphrase is not None:
            outcome = _unlock_and_configure_keychain(
                security_binary,
                canonical_home,
                paths,
                passphrase,
                create_first=False,
                skip_configure=cache_fresh,
            )
            if outcome == "ok":
                if not cache_fresh:
                    with _CACHE_LOCK:
                        _CONFIGURED_KEYCHAINS[paths.keychain_path] = time.monotonic()
                return True
            # Never wipe a user's valid keychain on transient errors (timeout, spawn failure, sandbox/IPC failure).
            if outcome == "transient_error":
                with _CACHE_LOCK:
                    _CONFIGURED_KEYCHAINS.pop(paths.keychain_path, None)
                return False
            # outcome == "auth_or_corrupt": fall through to recreate the unrecoverable isolated keychain.

        # Only reset an existing isolated keychain when passfile is missing/corrupt or unlock failed with auth error.
        if keychain_exists:
            if not _safe_unlink_inside_home(
                canonical_home, paths.keychain_path
            ) or not _safe_unlink_inside_home(canonical_home, paths.pass_file_path):
                with _CACHE_LOCK:
                    _CONFIGURED_KEYCHAINS.pop(paths.keychain_path, None)
                return False
            passphrase = None
        elif passphrase is None and os.path.lexists(paths.pass_file_path):
            if not _safe_unlink_inside_home(canonical_home, paths.pass_file_path):
                with _CACHE_LOCK:
                    _CONFIGURED_KEYCHAINS.pop(paths.keychain_path, None)
                return False

        if passphrase is None:
            passphrase = _create_fresh_pass_file(
                canonical_home, paths.pass_file_path
            ) or _read_existing_pass_file(canonical_home, paths.pass_file_path)
        if passphrase is None:
            with _CACHE_LOCK:
                _CONFIGURED_KEYCHAINS.pop(paths.keychain_path, None)
            return False

        outcome = _unlock_and_configure_keychain(
            security_binary,
            canonical_home,
            paths,
            passphrase,
            create_first=not _path_exists_nofollow(paths.keychain_path),
            skip_configure=False,
        )
        if outcome != "ok":
            with _CACHE_LOCK:
                _CONFIGURED_KEYCHAINS.pop(paths.keychain_path, None)
            return False

        with _CACHE_LOCK:
            _CONFIGURED_KEYCHAINS[paths.keychain_path] = time.monotonic()
        return True
    finally:
        if lock_fd is not None and fcntl is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                os.close(lock_fd)


__all__ = [
    "ISOLATED_MACOS_KEYCHAIN_FILENAME",
    "ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME",
    "IsolatedMacOsKeychainPaths",
    "ensure_isolated_macos_keychain",
    "invalidate_isolated_macos_keychain_cache",
    "reset_isolated_macos_keychain_cache",
    "resolve_isolated_macos_keychain_paths",
]
