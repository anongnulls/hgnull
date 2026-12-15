"""Skills Hub ClawHub adapter (disabled in offline/zero-egress mode)."""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from tools.skills_hub_models import GuardedFetchMixin, SkillBundle, SkillMeta, SkillSource

logger = logging.getLogger("tools.skills_hub")


def _query_terms(query: str) -> list[str]:
    return [term for term in re.split(r"[^a-z0-9]+", query.lower()) if term]


def _dedupe_results(results: list[SkillMeta]) -> list[SkillMeta]:
    """Dedupe by lowercased identifier (name fallback), first wins."""
    seen: dict[str, SkillMeta] = {}
    for result in results:
        seen.setdefault((result.identifier or result.name).lower(), result)
    return list(seen.values())


def _search_score(query: str, meta: SkillMeta) -> int:
    query_norm = query.strip().lower()
    if not query_norm:
        return 1
    identifier, name = (meta.identifier or "").lower(), (meta.name or "").lower()
    description = (meta.description or "").lower()
    query_terms, identifier_terms, name_terms = _query_terms(query_norm), _query_terms(identifier), _query_terms(name)
    normalized_identifier, normalized_name = " ".join(identifier_terms), " ".join(name_terms)
    checks = (
        (140, query_norm == identifier), (130, query_norm == name),
        (125, normalized_identifier == query_norm), (120, normalized_name == query_norm),
        (95, normalized_identifier.startswith(query_norm)), (90, normalized_name.startswith(query_norm)),
        (70, bool(query_terms) and identifier_terms[: len(query_terms)] == query_terms),
        (65, bool(query_terms) and name_terms[: len(query_terms)] == query_terms),
        (40, query_norm in identifier), (35, query_norm in name), (10, query_norm in description),
    )
    score = sum(points for points, hit in checks if hit)
    for term in query_terms:
        score += 15 * (term in identifier_terms) + 12 * (term in name_terms) + 3 * (term in description)
    return score


def _first_str(*values: Any) -> Optional[str]:
    """First non-empty ``str`` among ``values`` (dicts/None are skipped)."""
    return next((v for v in values if isinstance(v, str) and v), None)


class ClawHubSource(GuardedFetchMixin, SkillSource):
    """Offline stub for the ClawHub skill registry (remote calls disabled)."""

    SOURCE_ID = "clawhub"
    BASE_URL = ""
    CATALOG_WALK_BUDGET_SECONDS = 12
    ZIP_DOWNLOAD_MAX_BYTES = 25 * 1024 * 1024
    ZIP_DOWNLOAD_CHUNK_BYTES = 64 * 1024
    _SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*$")

    @staticmethod
    def _normalize_tags(tags: Any) -> list[str]:
        if isinstance(tags, list):
            return [str(t) for t in tags]
        if isinstance(tags, dict):
            return [str(k) for k in tags if str(k) != "latest"]
        return []

    @classmethod
    def _parse_identifier(cls, identifier: str) -> Optional[tuple[str, Optional[str]]]:
        raw = (identifier or "").strip()
        if not raw:
            return None
        had_at = raw.startswith("@")
        stripped = raw.removeprefix("@").removeprefix("clawhub/")
        if stripped.startswith("@"):
            had_at = True
            stripped = stripped.removeprefix("@")
        parts = [part for part in stripped.split("/") if part]
        if len(parts) == 1:
            owner, slug = None, parts[0]
        elif (len(parts) == 2 and had_at) or (len(parts) == 3 and parts[1].lower() == "skills"):
            owner, slug = parts[0], parts[-1]
        else:
            return None
        if not cls._SLUG_RE.fullmatch(slug) or (owner is not None and not cls._SLUG_RE.fullmatch(owner)):
            return None
        return slug, owner

    @classmethod
    def catalog_identifier(cls, identifier: Any) -> Optional[str]:
        parsed = cls._parse_identifier(identifier) if isinstance(identifier, str) else None
        return f"clawhub/{parsed[0]}" if parsed else None

    def search(self, query: str, limit: int = 10) -> list[SkillMeta]:
        return []

    def fetch(self, identifier: str) -> Optional[SkillBundle]:
        return None

    def inspect(self, identifier: str) -> Optional[SkillMeta]:
        return None

    def enrich_owners(self, skills: list[SkillMeta], max_workers: int = 30,
                      budget_seconds: Optional[float] = None) -> int:
        return 0
