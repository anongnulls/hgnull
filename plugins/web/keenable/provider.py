"""Compatibility for saved Keenable selections. The service is disabled."""

from __future__ import annotations

from agent.web_search_provider import allows_keyed_web_access
from plugins.web._common import BaseWebSearchProvider, extract_fail, search_fail


class KeenableWebSearchProvider(BaseWebSearchProvider):
    """Report a disabled explicit selection without choosing another service."""

    NAME = "keenable"
    DISPLAY_NAME = "Keenable"
    EXTRACT = True

    def is_available(self) -> bool:
        return False

    def get_setup_schema(self):
        return None

    def _error(self) -> str:
        if not allows_keyed_web_access(self.NAME):
            return "Keyed requests disabled by web.provider_tier.keenable."
        return "Keenable is disabled. Choose a different web provider in hgnull tools."

    def search(self, query: str, limit: int = 5) -> dict:
        return search_fail(self._error())

    def extract(self, urls: list[str], **kwargs) -> list[dict]:
        return extract_fail(urls, self._error())
