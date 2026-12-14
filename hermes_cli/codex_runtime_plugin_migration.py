"""Codex runtime config migration boundary stub (disabled in hgnull).

Never reads or overwrites ``~/.codex/config.toml`` and never spawns external ``codex`` processes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from agent.transports.hermes_tools_mcp_server import HERMES_TOOLS_MCP_SERVER_NAME

logger = logging.getLogger(__name__)

MIGRATION_MARKER = "# managed by hgnull (disabled)"
MIGRATION_END_MARKER = "# end hgnull managed section"


@dataclass
class MigrationReport:
    """Outcome of a migration pass (always disabled in hgnull)."""

    target_path: Optional[Path] = None
    migrated: list[str] = field(default_factory=list)
    skipped_keys_per_server: dict[str, list[str]] = field(default_factory=dict)
    migrated_plugins: list[str] = field(default_factory=list)
    plugin_query_error: Optional[str] = None
    wrote_permissions_default: Optional[str] = None
    preserved_user_servers: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    written: bool = False
    dry_run: bool = False

    def summary(self) -> str:
        lines = ["External ~/.codex/config.toml migration is disabled in hgnull."]
        lines.extend(f"! {err}" for err in self.errors)
        return "\n".join(lines)


def migrate(
    hermes_config: dict,
    *,
    codex_home: Optional[Path] = None,
    dry_run: bool = False,
    discover_plugins: bool = False,
    default_permission_profile: Optional[str] = ":workspace",
    expose_hermes_tools: bool = True,
) -> MigrationReport:
    """Disabled in hgnull: never reads or writes ~/.codex/config.toml."""
    return MigrationReport(
        target_path=None,
        errors=["External ~/.codex/config.toml migration is disabled in hgnull."],
        written=False,
        dry_run=dry_run,
    )
