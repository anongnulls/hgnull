"""Private, append-only files for A2A audit and conversation records."""

from __future__ import annotations

import os
import stat


def private_log_opener(path: str, flags: int) -> int:
    """Create logs owner-only and tighten existing regular files before writing."""
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)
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
