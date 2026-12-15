"""Small checks shared by fixtures that handle synthetic accounts and loopback HTTP."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit


def https_host(url: str, host: str) -> bool:
    """Compare the parsed authority, never a hostname prefix in a path or username."""
    try:
        parts = urlsplit(str(url))
        return (parts.scheme == "https" and parts.hostname == host
                and parts.username is None and parts.port in (None, 443))
    except ValueError:
        return False


def mentions_host(text: str, expected: str) -> bool:
    """Match a displayed hostname or URL token in prose, not a fragment of another domain."""
    return re.search(r"(?<![\w.-])" + re.escape(expected) + r"(?![\w@-]|\.\w)", text) is not None


def write_fixture(path: Path | str, text: str) -> None:
    """Publish synthetic state atomically with owner-only access, without following a final link."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text.encode("utf-8"))
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
