"""Filesystem operations for task artifacts shared by the dashboard and CLI."""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO, Iterator, Optional


@contextmanager
def _directory(path: Path, *, create: bool) -> Iterator[tuple[Path, Optional[int]]]:
    """Anchor a validated task directory to the configured board home or attachment pin."""
    from hermes_cli.kanban_db import kanban_home

    root = kanban_home()
    pin = os.environ.get("HGNULL_KANBAN_ATTACHMENTS_ROOT", "").strip()
    if create and pin and path.parent == Path(pin).expanduser():
        root = path.parent
    relative = path.relative_to(root)
    if ".." in relative.parts:
        raise ValueError("invalid task artifact directory")
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    directory = root / relative
    if os.name == "nt":
        # Windows does not support dir_fd. Recheck each ancestor for reparse points.
        from hermes_cli.kanban_db import _board_child

        current = root
        for part in relative.parts:
            current = _board_child(current, part)
            if create:
                current.mkdir(exist_ok=True)
        yield directory, None
        return

    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in relative.parts:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, mode=0o700, dir_fd=fd)
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield directory, fd
    finally:
        os.close(fd)


@contextmanager
def new_attachment(dest_dir: Path, safe_name: str) -> Iterator[tuple[Path, BinaryIO]]:
    """Create exclusively and roll back the new blob on stream or metadata failure."""
    if not safe_name or safe_name in (".", "..") or any(c in safe_name for c in "/\\:\0"):
        raise ValueError("invalid attachment filename")
    with _directory(dest_dir, create=True) as (directory, parent):
        stem, dot, ext = safe_name.partition(".")
        name, index = safe_name, 0
        while True:
            target = directory / name if parent is None else name
            try:
                fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                             0o600, dir_fd=parent)
                break
            except FileExistsError:
                index += 1
                name = f"{stem} ({index}){dot}{ext}"
        stream = os.fdopen(fd, "wb")
        created = None
        try:
            created = os.fstat(stream.fileno())
            yield directory / name, stream
            stream.close()
        except BaseException:
            # A second flush can fail too. Keep the original error and still
            # roll back only the file created by this upload.
            with suppress(Exception):
                stream.close()
            if created is not None:
                with suppress(OSError):
                    current = os.stat(target, dir_fd=parent, follow_symlinks=False)
                    if os.path.samestat(created, current):
                        os.unlink(target, dir_fd=parent)
            raise


def read_log(path: Path, tail_bytes: Optional[int]) -> tuple[Optional[str], int]:
    """Read the content and size from one ordinary file, without reopening by path."""
    try:
        with _directory(path.parent, create=False) as (directory, parent):
            target = directory / path.name if parent is None else path.name
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(target, flags, dir_fd=parent), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return None, 0
                size = info.st_size
                if tail_bytes is not None and size > tail_bytes:
                    stream.seek(size - tail_bytes)
                    # Keep a partial line only when it is the entire window.
                    if not stream.readline().endswith(b"\n"):
                        stream.seek(size - tail_bytes)
                encoding = "utf-8-sig" if tail_bytes is None else "utf-8"
                return stream.read().decode(encoding, errors="replace"), size
    except OSError:
        return None, 0
