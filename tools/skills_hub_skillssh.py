"""Skills Hub third-party directory adapter (disabled in offline/zero-egress mode)."""

import logging
import re
from typing import Any, Dict, List, Optional

from tools.skills_hub_github import GitHubAuth, GitHubSource, _split_repo_id
from tools.skills_hub_models import SkillBundle, SkillMeta, SkillSource

logger = logging.getLogger("tools.skills_hub")


def _strip_html(value: str) -> str:
    return re.sub(r"<[^>]+>", "", value)


class SkillsShSource(SkillSource):
    """Offline stub for the third-party skills-sh catalog adapter (remote calls disabled)."""

    BASE_URL = ""
    SEARCH_URL = ""
    SITEMAP_INDEX_URL = ""
    _ID_PREFIX_ALIASES = ("skills-sh/",)
    _STANDARD_BASE_PATHS = ("skills/", ".agents/skills/", ".claude/skills/")
    SOURCE_ID = "skills-sh"

    def __init__(self, auth: GitHubAuth):
        self.auth, self.github = auth, GitHubSource(auth=auth)

    def trust_level_for(self, identifier: str) -> str:
        return self.github.trust_level_for(self._normalize_identifier(identifier))

    def search(self, query: str, limit: int = 10) -> list[SkillMeta]:
        return []

    def fetch(self, identifier: str) -> Optional[SkillBundle]:
        return None

    def inspect(self, identifier: str) -> Optional[SkillMeta]:
        return None

    def _sitemap_catalog(self, limit: int) -> list[SkillMeta]:
        return []

    def _featured_skills(self, limit: int) -> list[SkillMeta]:
        return []

    def _fetch_detail_page(self, identifier: str) -> Optional[dict]:
        return None

    @classmethod
    def _normalize_identifier(cls, identifier: str) -> str:
        prefix = next((p for p in cls._ID_PREFIX_ALIASES if identifier.startswith(p)), "")
        return identifier[len(prefix):]

    @classmethod
    def _candidate_identifiers(cls, identifier: str) -> list[str]:
        split = _split_repo_id(identifier)
        if split is None:
            return [identifier]
        repo, path = split[0], split[1].lstrip("/")
        return list(dict.fromkeys([f"{repo}/{path}"] + [f"{repo}/{b}{path}" for b in cls._STANDARD_BASE_PATHS]))

    @staticmethod
    def _wrap_identifier(identifier: str) -> str:
        return f"skills-sh/{identifier}"
