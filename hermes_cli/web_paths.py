"""Path handling shared by the dashboard's local file and asset routes."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import re
import secrets
import stat

from fastapi import HTTPException


def _under_root(base: Path, relative: Path) -> Path:
    """Resolve links before parent references, then require a complete directory prefix."""
    allow_missing = getattr(os.path, "ALLOW_MISSING", False)
    root = os.path.realpath(base, strict=allow_missing)
    resolved = os.path.realpath(os.path.join(root, relative), strict=allow_missing)
    if resolved == root:
        return Path(root)
    if not resolved.startswith(os.path.join(root, "")):
        raise HTTPException(403, "Path outside selected directory")
    return Path(resolved)


def _drive_root(drive: str) -> Path:
    """Select a registered Windows drive without probing a client-supplied device."""
    if len(drive) != 2 or not drive.isascii() or not drive[0].isalpha() or drive[1] != ":":
        raise HTTPException(400, "Invalid drive")
    try:
        if hasattr(os, "listdrives"):
            drives = os.listdrives()
        else:  # Python 3.11 on Windows
            import ctypes

            mask = ctypes.windll.kernel32.GetLogicalDrives()
            drives = [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]
    except OSError:
        raise HTTPException(400, "Cannot list local drives") from None
    for root in drives:
        if root.upper() == drive.upper() + "\\":
            return Path(root)
    raise HTTPException(400, "Unknown drive")


def local_path(
    text: str, *, session_base: str | None = None, preserve_leaf: bool = False, media_only: bool = False,
) -> Path:
    """Rebuild a local selection from ordinary filesystem components.

    Keep relative paths relative: different routes use different workspace
    roots. Only the current user's home may be abbreviated.
    """
    from agent.file_safety import get_nt_namespace_error

    if get_nt_namespace_error(text) or any(ord(char) < 32 for char in text):
        raise HTTPException(400, "Invalid local path")
    path = Path(text)
    parts = path.parts
    normalized = text.replace("\\", "/")
    if normalized.startswith("//"):
        # Only Windows media streams can address a loopback share. Resolving
        # an arbitrary authority could initiate outbound SMB authentication.
        prefix = "//127.0.0.1/"
        if not (media_only and os.name == "nt" and normalized.startswith(prefix)):
            raise HTTPException(400, "Invalid local path")
        # Parse the share as a relative component, not as the drive of
        # a UNC path. Reject spellings that the path parser would collapse.
        suffix = normalized[len(prefix):]
        components = Path(suffix).parts
        if (len(components) < 2 or "/".join(components) != suffix
                or any(part.endswith((" ", ".")) for part in components)):
            raise HTTPException(400, "Invalid media share path")
        share = components[0]
        if os.path.basename(share) != share or not re.fullmatch(r"[\w-][\w .-]*", share):
            raise HTTPException(400, "Invalid media share name")
        result = Path(prefix + share + "/")
        parts = components[1:]
    elif text.startswith("~"):
        if parts[0] != "~":
            raise HTTPException(400, "Invalid local path component")
        result = Path.home()
        parts = parts[1:]
    elif path.anchor:
        if path.drive:
            if not path.is_absolute():
                raise HTTPException(400, "Invalid drive")
            result = _drive_root(path.drive)
        else:
            result = Path(os.sep)
        parts = parts[1:]
    else:
        result = Path()

    for part in parts:
        if part == "..":
            if not session_base or path.anchor or text.startswith("~") or not Path(session_base).is_absolute():
                raise HTTPException(400, "Invalid local path component")
        elif (os.path.basename(part) != part
              or (os.name == "nt" and (":" in part or getattr(os.path, "isreserved", lambda _: False)(part)))):
            raise HTTPException(400, "Invalid local path component")
        result /= part
    if ".." in parts:
        # A session export may refer to ../project/file from project itself.
        resolved = _under_root(Path(session_base), result)
        if preserve_leaf and result.name and result.name != "..":
            # The write guard must examine the original link chain as well
            # as the contained final target.
            return _under_root(Path(session_base), result.parent) / result.name
        return resolved
    return result


def asset_path(base: Path, relative: str) -> Path:
    """Check both the route spelling and the real file below the supplied asset root."""
    if "\\" in relative or ":" in relative or relative.startswith(("/", "~")):
        raise HTTPException(403, "Invalid asset path")
    try:
        return _under_root(base, local_path(relative))
    except (ValueError, RuntimeError, OSError, HTTPException):
        raise HTTPException(403, "Path traversal blocked") from None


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


def open_regular(path: Path):
    """Open an authorized canonical file without following new links. The caller closes it."""
    if os.name == "nt":
        if path.resolve(strict=True) != path:
            raise HTTPException(403, "File changed")
        stream = path.open("rb")
    else:
        with _parent_fd(path) as parent:
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
            stream = os.fdopen(fd, "rb")
    try:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise HTTPException(400, "Expected a regular file")
        return stream
    except BaseException:
        stream.close()
        raise


@contextlib.contextmanager
def read_regular(path: Path):
    """Read an authorized file and release its descriptor on every exit."""
    with open_regular(path) as stream:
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
