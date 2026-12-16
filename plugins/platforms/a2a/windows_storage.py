"""Windows descriptor opening for private A2A logs."""

from __future__ import annotations

import ntpath
import os
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath

from hermes_dir_acl import FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_REPARSE_POINT, _strip_win32_prefix

_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_READ_ATTRIBUTES = 0x80


def _check_handle(api, handle, expected: Path, *, directory: bool) -> None:
    if api.GetFileType(handle) != 1:  # FILE_TYPE_DISK
        raise OSError("Expected a disk-backed profile log")
    info = api.GetFileInformationByHandle(handle)
    if info[0] & FILE_ATTRIBUTE_REPARSE_POINT or bool(info[0] & FILE_ATTRIBUTE_DIRECTORY) != directory:
        raise OSError("Unexpected profile log path component")
    if not directory and info[7] != 1:
        raise OSError("Expected a single-link profile log")
    actual = _strip_win32_prefix(api.GetFinalPathNameByHandle(handle, 0))
    if ntpath.normcase(actual) != ntpath.normcase(_strip_win32_prefix(str(expected))):
        raise OSError("Profile log handle resolved to a different path")


def _reserved(part: str) -> bool:
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    # Python 3.11 and 3.12 lack ntpath.isreserved.
    return PureWindowsPath(part).is_reserved() or ":" in part or part.endswith((".", " "))


def open_log(home: Path, relative: Path, flags: int, *, append: bool) -> int:
    """Pin each parent without delete sharing and transfer only the verified leaf to the CRT."""
    from hermes_cli import windows_ssh_runtime as windows

    if relative.anchor or not relative.parts or any(part == ".." or _reserved(part) for part in relative.parts):
        raise OSError("Reserved Windows log path")
    try:
        import msvcrt

        w = windows._win32()
    except (ImportError, RuntimeError) as exc:
        raise OSError("Windows profile log security support unavailable") from exc
    api, con = w.win32file, w.win32con

    def create(path, access, share, security, disposition, options):
        try:
            return api.CreateFile(str(path), access, share, security, disposition, options, None)
        except w.pywintypes.error as exc:
            # Only a missing name indicates an unclaimed context. Fail closed
            # on failures to inspect a handle already opened.
            if disposition == con.OPEN_EXISTING and exc.winerror in (2, 3):
                raise FileNotFoundError("Profile log does not exist") from exc
            raise

    try:
        with ExitStack() as parents:
            current = home
            for part in ("", *relative.parts[:-1]):
                current = current / part
                parent = create(current, _READ_ATTRIBUTES, con.FILE_SHARE_READ, None,
                                con.OPEN_EXISTING, _OPEN_REPARSE_POINT | _BACKUP_SEMANTICS)
                parents.callback(parent.Close)
                _check_handle(api, parent, current, directory=True)

            path = current / relative.name
            # Generic write is needed for the ownership stamp's FlushFileBuffers.
            access = con.GENERIC_READ | (con.GENERIC_WRITE if append else 0)
            leaf = create(path, access, con.FILE_SHARE_READ | con.FILE_SHARE_WRITE,
                          windows._security_attributes() if append else None,
                          con.OPEN_ALWAYS if append else con.OPEN_EXISTING,
                          _OPEN_REPARSE_POINT | con.FILE_ATTRIBUTE_NORMAL)
            try:
                _check_handle(api, leaf, path, directory=False)
                windows._verify_security(leaf)
            except BaseException:
                leaf.Close()
                raise
            raw = leaf.Detach()
            try:
                return msvcrt.open_osfhandle(raw, flags | os.O_BINARY | os.O_NOINHERIT)
            except BaseException:
                api.CloseHandle(raw)
                raise
    except w.pywintypes.error as exc:
        raise OSError("Cannot securely open Windows profile log") from exc
