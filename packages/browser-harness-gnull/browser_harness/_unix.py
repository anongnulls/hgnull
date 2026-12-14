"""AF_UNIX operations on profile sockets, including long absolute paths."""
from __future__ import annotations

import errno
import os
from pathlib import Path
import socket
import subprocess
import sys


# A relative socket address can be as short as the filename. Only the small
# child changes working directory. The descriptor refers to the same socket
# in both processes, so the parent can subsequently listen or send as usual.
_RELATIVE_OPERATION = """
import os, socket, sys
fd, op, name, timeout = sys.argv[1:]
with socket.socket(fileno=int(fd)) as sock:
    try:
        if op == 'bind':
            os.umask(0o077)
            sock.bind(name)
        else:
            sock.settimeout(float(timeout) if timeout else None)
            sock.connect(name)
    except OSError as exc:
        print(exc.errno or 0)
        sys.exit(1)
"""


def _operate(sock: socket.socket, path: Path, op: str) -> None:
    # macOS allows 103 bytes plus NUL and Linux allows 107 plus NUL.
    if len(os.fsencode(path)) <= (107 if sys.platform.startswith("linux") else 103):
        if op == "bind":
            sock.bind(str(path))
        else:
            sock.connect(str(path))
        return

    fd = sock.fileno()
    timeout = sock.gettimeout()
    try:
        child = subprocess.run(
            [sys.executable, "-IS", "-c", _RELATIVE_OPERATION, str(fd), op, path.name,
             "" if timeout is None else str(timeout)],
            cwd=path.parent, pass_fds=(fd,), env={}, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=timeout or 5.0,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("Browser socket timed out") from exc
    if child.returncode:
        code = child.stdout.strip()
        number = int(code) if code.isdigit() else errno.EIO
        if not number:
            raise TimeoutError("Browser socket timed out")
        raise OSError(number, os.strerror(number), path)


def bind(sock: socket.socket, path: Path) -> None:
    _operate(sock, path, "bind")


def connect(path: Path, timeout: float) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        _operate(sock, path, "connect")
        return sock
    except BaseException:
        sock.close()
        raise
