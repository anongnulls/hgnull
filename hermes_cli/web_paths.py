"""Path handling shared by the dashboard's local file and asset routes."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import secrets
import stat

from fastapi import HTTPException


def local_path(text: str, *, session_base: str | None = None) -> Path:
    """Parse a local file selection before resolving or accessing it.

    Only the current user's home may be abbreviated. In particular, expanding
    ~other could otherwise consult a directory service before authorization.
    """
    from agent.file_safety import get_nt_namespace_error

    if (get_nt_namespace_error(text) or text.replace("\\", "/").startswith("//")
            or any(ord(char) < 32 for char in text)):
        raise HTTPException(400, "Invalid local path")
    path = Path(text)
    if (".." in path.parts and session_base and not path.is_absolute()
            and not text.startswith("~") and Path(session_base).is_absolute()):
        # Session exports may use ../project/file for project/file. Authorize the
        # actual target, resolving symlinks before the parent components.
        base = Path(session_base).resolve()
        target = (base / path).resolve()
        if target.is_relative_to(base):
            return target
    if ".." in path.parts or (text.startswith("~") and path.parts[0] != "~"):
        raise HTTPException(400, "Invalid local path component")
    if os.name == "nt" and any(":" in part for part in path.parts if part != path.anchor):
        raise HTTPException(400, "Invalid local path component")
    return Path.home().joinpath(*path.parts[1:]) if text.startswith("~") else path


def asset_path(base: Path, relative: str) -> Path:
    """Check both the route spelling and the real file below the supplied asset root."""
    if "\\" in relative or ":" in relative or relative.startswith(("/", "~")):
        raise HTTPException(403, "Invalid asset path")
    try:
        root = base.resolve()
        path = (root / local_path(relative)).resolve()
        path.relative_to(root)
    except (ValueError, RuntimeError, OSError, HTTPException):
        raise HTTPException(403, "Path traversal blocked") from None
    return path


@contextlib.contextmanager
def _parent_fd(path: Path):
    """Pin each component of a previously canonicalized path without following new symlinks."""
    if not path.is_absolute() or ".." in path.parts or not path.name:
        raise HTTPException(400, "Expected an absolute file path")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def read_regular(path: Path):
    """Open the already authorized canonical file and verify its type on the handle."""
    if os.name == "nt":
        if path.resolve(strict=True) != path:
            raise HTTPException(403, "File changed")
        stream = path.open("rb")
    else:
        with _parent_fd(path) as parent:
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
            stream = os.fdopen(fd, "rb")
    with stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise HTTPException(400, "Expected a regular file")
        yield stream


def save_text(path: Path, text: str, expected: os.stat_result | None) -> None:
    """Replace the checked file in a pinned directory, preserving existing permissions."""
    if os.name == "nt":
        from utils import atomic_write_text

        if path.resolve() != path:
            raise HTTPException(403, "File changed")
        atomic_write_text(path, text, preserve_mode=True)
        return
    with _parent_fd(path) as parent:
        def check_target():
            try:
                current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                current = None
            if (current is None) != (expected is None) or (
                current is not None and not os.path.samestat(current, expected)
            ):
                raise HTTPException(409, "File changed during save")

        check_target()
        name = f".save-{secrets.token_hex(16)}"
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                output.write(text)
                output.flush()
                if expected is not None:
                    if (expected.st_uid, expected.st_gid) != (os.geteuid(), os.getegid()):
                        os.fchown(fd, expected.st_uid, expected.st_gid)
                    os.fchmod(fd, expected.st_mode & 0o777)
                os.fsync(fd)
            check_target()
            os.replace(name, path.name, src_dir_fd=parent, dst_dir_fd=parent)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=parent)
            raise
