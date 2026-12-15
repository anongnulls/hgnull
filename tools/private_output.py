"""Owner-only scratch files for local tool results and media."""

import os
from pathlib import Path
import tempfile


def write_private_bytes(path: Path, data: bytes) -> None:
    """Replace the cache entry itself, even when it is a link to another file."""
    # A same-directory temporary file starts at 0600. Replacing the entry
    # keeps that mode even when an older cache file had broader permissions.
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with handle:
            handle.write(data)
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
