"""Private, append-only files for A2A audit and conversation records."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from hermes_constants import get_hermes_home


def private_log_opener(path: str, flags: int) -> int:
    """Create logs owner-only and tighten existing regular files before writing."""
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise OSError("Cannot securely open profile logs on this platform")
    home = get_hermes_home()
    try:
        relative = Path(path).relative_to(home)
    except ValueError as exc:
        raise OSError("Log is outside the active profile") from exc
    if not relative.parts or ".." in relative.parts or flags & os.O_TRUNC or not flags & os.O_APPEND:
        raise OSError("Expected an append-only profile log")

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
        if hasattr(os, "fchmod") and stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return fd
    except BaseException:
        os.close(fd)
        raise


def archive_text(text: str) -> str:
    """Force the credential scrub, including URL credentials, before persistence."""
    from agent.redact import redact_for_egress

    return redact_for_egress(text, urls=True)
