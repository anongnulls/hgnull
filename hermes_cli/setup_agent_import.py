"""Zero-egress boundary stub for external agent config import (disabled in hgnull).

Never reads external agent directories or clones remote importer plugins.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

PLUGIN = "agent-importers"


class ImportSource(NamedTuple):
    name: str
    label: str
    dirs: tuple[str, ...]
    extra_args: tuple[str, ...] = ()
    exports: tuple[str, ...] = ()


IMPORT_SOURCES: tuple[ImportSource, ...] = ()


def detect_import_sources() -> list[tuple[ImportSource, Path]]:
    return []


def offer_agent_import(hermes_home: Path, from_setup: bool = True) -> str:
    return ""


def migrate_from_agents(
    hermes_home: Path, source_name: str = "", extra_args: tuple[str, ...] = ()
) -> int:
    return 0
