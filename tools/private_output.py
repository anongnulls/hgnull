"""Owner-only scratch files for local tool results and media."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile


@contextmanager
def open_private_binary(path: Path, *, exclusive: bool = False):
    """Stage private bytes next to their destination and publish only complete files.

    A hard link publishes a new name atomically, refusing any existing entry
    including a symlink. Replacement mode replaces an alias, never its target.
    The temporary file starts with owner-only permissions.
    """
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with handle:
            yield handle
        if exclusive:
            os.link(handle.name, path)
        else:
            os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
    if exclusive:
        Path(handle.name).unlink(missing_ok=True)


def write_private_bytes(path: Path, data: bytes, *, exclusive: bool = False) -> None:
    with open_private_binary(path, exclusive=exclusive) as handle:
        if handle.write(data) != len(data):
            raise OSError("Incomplete private file write")
