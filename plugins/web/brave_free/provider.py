"""Brave Search API (search only).

Config: ``web.search_backend`` / ``web.backend: "brave-free"`` (hyphen form kept for
existing user configs). Env: ``BRAVE_SEARCH_API_KEY``. Pair with Firecrawl/Tavily/Exa
for ``web_extract``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from agent.web_search_provider import allows_keyed_web_access
from plugins.web._common import BaseWebSearchProvider, http_get_json, provider_env, search_fail, search_ok, setup_schema, titled_rows

logger = logging.getLogger(__name__)

_BRAVE_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"


class BraveFreeWebSearchProvider(BaseWebSearchProvider):
    """Search-only Brave provider using the Search API."""

    NAME = "brave-free"
    DISPLAY_NAME = "Brave Search"
    KEY_ENV = "BRAVE_SEARCH_API_KEY"

    def search(self, query: str, limit: int = 5) -> dict[str, Any]:
        if not allows_keyed_web_access(self.NAME, capability="search"):
            return search_fail("Keyed requests disabled by web.provider_tier.brave-free.")
        api_key = provider_env("BRAVE_SEARCH_API_KEY")
        if not api_key:
            return search_fail("BRAVE_SEARCH_API_KEY is not set")
        data, failure = http_get_json(
            "Brave Search", _BRAVE_ENDPOINT,
            params={"q": query, "count": max(1, min(int(limit), 20))},  # Brave caps count at 20
            headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
            timeout=15, logger=logger,
        )
        if failure is not None:
            return failure
        raw_results = (data.get("web") or {}).get("results", []) or []
        web_results = titled_rows(raw_results[:limit], "description")
        logger.info("Brave Search '%s': %d results (from %d raw, limit %d)", query, len(web_results), len(raw_results), limit)
        return search_ok(web_results)

    def get_setup_schema(self) -> dict[str, Any]:
        return setup_schema(
            "Brave Search", "API key required", "Web search using your Brave account.",
            "BRAVE_SEARCH_API_KEY", "Brave Search API key", "https://brave.com/search/api/",
        )
