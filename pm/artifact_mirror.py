"""Disabled artifact-mirror stub for hgnull (zero external Nous mirror fallback)."""
from __future__ import annotations

import os
from pathlib import Path
import re

from pm.downloader import Source
from pm.index_config import npm_registry, npm_registry_url

KEY_PREFIX = ""
PUBLIC_PREFIX = ""


def object_key(sha256: str) -> str:
    if not isinstance(sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", sha256):
        raise ValueError("A pinned input requires a full lowercase SHA256")
    return sha256


def mirror_url(sha256: str) -> str:
    object_key(sha256)
    return ""


def pinned_source(url: str, dest: Path, sha256: str) -> Source:
    """Return a pinned Source with zero Nous artifact-mirror fallback."""
    object_key(sha256)
    mirrored = npm_registry_url(url, os.environ)
    registry = npm_registry(os.environ) if mirrored != url else ""
    return Source(
        mirrored,
        dest,
        sha256,
        fallbacks=(),
        http_mirror=registry if registry.startswith("http://") else "",
    )
