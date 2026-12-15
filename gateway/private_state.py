"""Access existing local metadata without following a substituted leaf."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import BinaryIO


def state_path(path: Path | str) -> Path:
    """A local state path may be under a linked profile root but must not traverse upwards."""
    path = Path(path)
    if ".." in path.parts or "\x00" in str(path):
        raise ValueError("Invalid local state path")
    return path


def open_metadata(path: Path, *, writable: bool = False) -> BinaryIO:
    """Open existing regular state only. Never create a lock during a liveness check."""
    path = state_path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise PermissionError("Expected a regular state file")
    flags = os.O_RDWR if writable else os.O_RDONLY
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        if not os.path.samestat(before, os.fstat(fd)):
            raise PermissionError("State file changed during open")
        return os.fdopen(fd, "r+b" if writable else "rb")
    except BaseException:
        os.close(fd)
        raise


def read_metadata(path: Path) -> str:
    """Decode gateway JSON metadata including a possible Windows BOM."""
    with open_metadata(path) as stream:
        return stream.read().decode("utf-8-sig")
