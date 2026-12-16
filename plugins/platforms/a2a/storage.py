"""Private, append-only files for A2A audit and conversation records."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from hermes_constants import get_hermes_home


def private_log_opener(path: str, flags: int) -> int:
    """Create logs owner-only and tighten existing regular files before writing."""
    if flags & os.O_TRUNC or not flags & os.O_APPEND:
        raise OSError("Expected an append-only profile log")
    return _open_log(path, flags, append=True)


def private_log_reader(path: str, flags: int) -> int:
    """Apply the same containment checks to owner and history reads."""
    if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
        raise OSError("Expected a read-only profile log")
    return _open_log(path, flags, append=False)


def _open_log(path: str, flags: int, *, append: bool) -> int:
    home = get_hermes_home()
    try:
        relative = Path(path).relative_to(home)
    except ValueError as exc:
        raise OSError("Log is outside the active profile") from exc
    if not relative.parts or ".." in relative.parts:
        raise OSError("Expected a path below the active profile")
    if os.name == "nt":
        from .windows_storage import open_log

        return open_log(home.resolve(strict=True), relative, flags, append=append)
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise OSError("Cannot securely open profile logs on this platform")

    # Only the configured home can be an alias. Pin each directory below it
    # before opening the next component, including the final log file.
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(home.resolve(strict=True), directory_flags)
    try:
        for component in relative.parts[:-1]:
            child = os.open(component, directory_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(relative.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    except NotImplementedError as exc:
        raise OSError("Directory-relative log access is unavailable") from exc
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("Expected a private regular log file")
        if append and hasattr(os, "fchmod") and stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return fd
    except BaseException:
        os.close(fd)
        raise


def archive_text(text: str) -> str:
    """Force the credential scrub, including URL credentials, before persistence."""
    from agent.redact import redact_for_egress

    return redact_for_egress(text, urls=True)
