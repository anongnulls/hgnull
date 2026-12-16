"""Private UTF-8 files for batch journals and exports."""
from __future__ import annotations

import os
import stat
from typing import Literal, TextIO


def open_private_text(path: str | os.PathLike[str], mode: Literal["a", "a+", "x", "r", "w"] = "a") -> TextIO:
    """Open an ordinary file under a caller-selected directory, refusing aliases.

    Require a single link, and on POSIX keep both new and resumed files
    owner-only. Windows file access is controlled by the directory's ACL.
    """
    if mode not in ("a", "a+", "x", "r", "w"):
        raise ValueError("unsupported private file mode")
    flags = os.O_RDONLY
    if mode != "r":
        flags = os.O_RDWR if mode == "a+" else os.O_WRONLY
        flags |= os.O_CREAT
        if mode == "x":
            flags |= os.O_EXCL
        elif mode.startswith("a"):
            flags |= os.O_APPEND
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        entry = os.lstat(path)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or not os.path.samestat(info, entry)
                or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError("private output requires an ordinary, unlinked file")
        if os.name == "posix":
            if info.st_uid != os.geteuid():
                raise PermissionError("private output must belong to the current user")
            if stat.S_IMODE(info.st_mode) != 0o600:
                if mode == "r":
                    raise PermissionError("private input requires owner-only permissions")
                os.fchmod(fd, 0o600)
        if mode == "w":
            # Never truncate before validating the descriptor, owner and link count.
            os.ftruncate(fd, 0)
        return os.fdopen(fd, mode, encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
