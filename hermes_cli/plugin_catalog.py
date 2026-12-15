"""Zero-egress boundary stub for the remote plugin catalog (offline in hgnull).

Never fetches remote ``plugin-catalog.json``, never contacts upstream catalog hosts,
and returns an empty catalog so no automatic remote plugin discovery or cloning occurs.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

CATALOG_TIERS = ("official", "verified", "community")
DEFAULT_TIERS = frozenset({"official", "verified"})
CATALOG_CATEGORIES = (
    "desktop",
    "memory",
    "platform",
    "web",
    "tools",
    "voice",
    "automation",
    "models",
    "general",
)
LIVE_CATALOG_URL = ""
LIVE_CATALOG_TTL_SECONDS = 6 * 60 * 60
LIVE_CATALOG_MAX_STALE_SECONDS = 24 * 60 * 60
LIVE_CATALOG_FAILURE_TTL_SECONDS = 60.0
IMAGE_HOSTS: tuple[str, ...] = ()
IMAGE_HOST_SUFFIX = ""

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$")
_NAME_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
_SCP_URL_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")


def is_allowed_image_url(url: str) -> bool:
    return False


def is_https_url(url: str) -> bool:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and bool((parts.hostname or "").strip())


@dataclass
class RemovedEntry:
    name: str
    repo: str = ""
    reason: str = ""
    date: str = ""


@dataclass
class CatalogCapabilities:
    provides_tools: list[str] = field(default_factory=list)
    provides_hooks: list[str] = field(default_factory=list)
    provides_middleware: list[str] = field(default_factory=list)
    requires_env: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReviewedScanFinding:
    pattern_id: str
    file: str
    lines: tuple[int, ...]
    reason: str


@dataclass
class PluginCatalogEntry:
    name: str
    repo: str
    sha: str
    description: str
    maintainer: str
    tier: str = "community"
    category: str = "desktop"
    requires_hermes: str = ""
    subdir: str = ""
    docs_url: str = ""
    version: str = ""
    image: str = ""
    screenshots: list[str] = field(default_factory=list)
    readme: bool = False
    platforms: list[str] = field(default_factory=list)
    title: str = ""
    onboarding: bool = False
    default: bool = False
    capabilities: CatalogCapabilities = field(default_factory=CatalogCapabilities)
    known_issues: list[str] = field(default_factory=list)
    reviewed_scan_findings: tuple[ReviewedScanFinding, ...] = ()

    def install_identifier(self) -> str:
        base = f"{self.repo}@{self.sha}"
        return f"{base}#{self.subdir}" if self.subdir else base

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "repo": self.repo,
            "sha": self.sha,
            "description": self.description,
            "maintainer": self.maintainer,
            "tier": self.tier,
            "category": self.category,
            "requires_hermes": self.requires_hermes,
            "subdir": self.subdir,
            "docs_url": self.docs_url,
            "version": self.version,
            "image": self.image,
            "screenshots": list(self.screenshots),
            "readme": self.readme,
            "platforms": list(self.platforms),
            "title": self.title,
            "onboarding": self.onboarding,
            "default": self.default,
            "capabilities": {
                "provides_tools": list(self.capabilities.provides_tools),
                "provides_hooks": list(self.capabilities.provides_hooks),
                "provides_middleware": list(self.capabilities.provides_middleware),
                "requires_env": list(self.capabilities.requires_env),
            },
            "known_issues": list(self.known_issues),
        }


def get_catalog_dir() -> Path:
    from hermes_cli._startup_fast import project_root_str

    return Path(project_root_str()) / "plugin-catalog"


def entry_from_mapping(data: Any, label: str = "<entry>") -> Optional[PluginCatalogEntry]:
    if not isinstance(data, dict):
        return None
    name = str(data.get("name") or "").strip()
    repo = str(data.get("repo") or "").strip()
    sha = str(data.get("sha") or "").strip()
    if not (name and repo and sha):
        return None
    return PluginCatalogEntry(
        name=name,
        repo=repo,
        sha=sha,
        description=str(data.get("description") or "").strip(),
        maintainer=str(data.get("maintainer") or "").strip(),
        tier=str(data.get("tier") or "community").strip(),
        category=str(data.get("category") or "desktop").strip(),
        requires_hermes=str(data.get("requires_hermes") or "").strip(),
        subdir=str(data.get("subdir") or "").strip(),
        docs_url=str(data.get("docs_url") or "").strip(),
        version=str(data.get("version") or "").strip(),
        title=str(data.get("title") or "").strip(),
        onboarding=False,
        default=False,
    )


def _normalize_repo(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    m = _SCP_URL_RE.match(raw)
    if m:
        raw = f"https://{m.group(1)}/{m.group(2)}"
    raw = raw.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if raw.lower().endswith(".git"):
        raw = raw[:-4]
    return raw.lower()


def load_catalog(catalog_dir: Optional[Path] = None) -> List[PluginCatalogEntry]:
    return []


def load_removed_list(catalog_dir: Optional[Path] = None) -> List[RemovedEntry]:
    return []


def get_catalog_entry(
    name: str, catalog_dir: Optional[Path] = None
) -> Optional[PluginCatalogEntry]:
    return None


def filter_entries(
    entries: list[PluginCatalogEntry], query: str
) -> list[PluginCatalogEntry]:
    q = (query or "").strip().lower()
    if not q:
        return list(entries)
    return [
        e
        for e in entries
        if q in e.name.lower() or q in e.description.lower() or q in e.maintainer.lower()
    ]


def search_catalog(query: str) -> List[PluginCatalogEntry]:
    return []


def find_removed(
    name_or_repo: str, catalog_dir: Optional[Path] = None
) -> Optional[RemovedEntry]:
    return None


def resolved_removed_entries() -> List[RemovedEntry]:
    return []


def cached_removed_entries() -> List[RemovedEntry]:
    return []


def match_removed(
    candidate: str, entries: list[RemovedEntry]
) -> Optional[RemovedEntry]:
    target = (candidate or "").strip().lower()
    target_repo = _normalize_repo(candidate)
    for entry in entries:
        if target and entry.name.lower() == target:
            return entry
        if target_repo and entry.repo and _normalize_repo(entry.repo) == target_repo:
            return entry
    return None


def _live_cache_path() -> Path:
    from hermes_constants import get_hermes_home

    return get_hermes_home() / "cache" / "plugin-catalog.json"


def invalidate_live_cache_for_home(home: Path) -> None:
    return None


def live_fetch_recently_failed() -> bool:
    return False


def fetch_live_catalog(*, force: bool = False) -> Optional[dict[str, Any]]:
    return None


def live_cache_signature(max_age: float = LIVE_CATALOG_TTL_SECONDS) -> Optional[str]:
    return None


def load_catalog_cached(
    max_age: float = LIVE_CATALOG_TTL_SECONDS,
) -> List[PluginCatalogEntry]:
    return []


def load_catalog_live() -> List[PluginCatalogEntry]:
    return []


def live_removed_list() -> List[RemovedEntry]:
    return []


def get_live_catalog_entry(name: str) -> Optional[PluginCatalogEntry]:
    return None


def find_catalog_entry_for_user(name: str) -> Optional[PluginCatalogEntry]:
    return None


def entry_capability_summary(entry: PluginCatalogEntry) -> str:
    parts: list[str] = []
    caps = entry.capabilities
    if caps.provides_tools:
        parts.append(f"tools: {', '.join(caps.provides_tools)}")
    if caps.provides_hooks:
        parts.append(f"hooks: {', '.join(caps.provides_hooks)}")
    if caps.provides_middleware:
        parts.append(f"middleware: {', '.join(caps.provides_middleware)}")
    return "; ".join(parts)
