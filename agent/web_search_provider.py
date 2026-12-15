"""Web Search Provider ABC.

The single plugin-facing surface every web provider (brave-free, ddgs, searxng,
exa, parallel, tavily, keenable, firecrawl) implements; registered via
``PluginContext.register_web_search_provider()`` and selected by
``web.search_backend`` / ``web.extract_backend`` / ``web.backend``.

Response shapes (legacy contract, the tool wrapper does not translate)::

    search:  {"success": True, "data": {"web": [{"title", "url", "description", "position"}, ...]}}
    extract: {"success": True, "data": [{"url", "title", "content", "raw_content", "metadata"}, ...]}
    failure: {"success": False, "error": str}
"""

from __future__ import annotations

import abc
from typing import Any, Dict, List

from agent.provider_base import ProviderBase


def allows_keyed_web_access(name: str, web: dict | None = None, *, capability: str | None = None) -> bool:
    """Never infer direct billing permission from a managed or free-only choice."""
    from tools.tool_backend_helpers import NOUS_MANAGED_PROVIDER, web_capability_selection

    if web is None:
        try:
            from hermes_cli.config import load_config

            web = load_config().get("web", {})
        except Exception:
            return False
    if not isinstance(web, dict):
        return False
    routes = {cap: web_capability_selection(web, cap) for cap in ("search", "extract")}
    if NOUS_MANAGED_PROVIDER in routes.values():
        # A provider can be available for its direct capability only. Recheck
        # the individual capability at dispatch, even if a client is cached.
        if capability is None:
            if name not in routes.values():
                return False
        elif routes.get(capability) != name:
            return False
    if name in {"ddgs", "searxng"}:
        return True
    tiers = web.get("provider_tier", {})
    if not isinstance(tiers, dict):
        return False
    return str(tiers.get(name, "")).strip().lower() in {"", "auto", "paid"}


def require_keyed_web_access(name: str, capability: str | None = None) -> None:
    if not allows_keyed_web_access(name, capability=capability):
        from tools.tool_backend_helpers import NOUS_MANAGED_PROVIDER, WEB_GATEWAY_DISABLED, read_web_capability_selection

        if read_web_capability_selection(capability) == NOUS_MANAGED_PROVIDER:
            raise ValueError(WEB_GATEWAY_DISABLED)
        raise ValueError(f"Keyed requests disabled for {name}. Check web.provider_tier.{name} in your profile.")


def get_provider_env(name: str) -> str:
    """Resolve keys and endpoint overrides through the same profile policy.

    A bound scope owns even an empty value. Never retry a denied lookup in
    the launch environment or the launch profile's file.
    """
    from agent.secret_scope import current_secret_scope, get_secret_str, is_multiplex_active

    if current_secret_scope() is not None or is_multiplex_active():
        return get_secret_str(name).strip()
    from hermes_cli.config import get_env_value

    return (get_env_value(name) or "").strip()


class WebSearchProvider(ProviderBase):
    """Abstract base class for a web search/extract backend: implement :meth:`is_available`
    and at least one of :meth:`search` / :meth:`extract`; the ``supports_*`` flags route each capability."""

    @abc.abstractmethod
    def is_available(self) -> bool:
        """True when this provider can service calls. Cheap check only (env var, importable
        dep, instance URL) — NO network; runs at tool registration and on every ``hgnull tools`` paint."""

    def supports_search(self) -> bool:
        """True if this provider implements :meth:`search`."""
        return True

    def is_keyless_available(self) -> bool:
        """True when this provider can serve calls WITHOUT credentials (public anonymous
        free tiers such as Exa / Parallel MCP); used only when NO provider is configured or
        keyed. Must never make :meth:`is_available` True, or the legacy preference walk would
        route keyed users onto a higher-priority backend's free tier. Cheap, no network."""
        return False

    def supports_extract(self) -> bool:
        """True if this provider implements :meth:`extract` (sync or ``async def`` —
        the dispatcher awaits coroutine functions)."""
        return False

    def search(self, query: str, limit: int = 5) -> dict[str, Any]:
        """Execute a web search. Callers gate on :meth:`supports_search`."""
        raise NotImplementedError(
            f"{self.name} does not support search (override supports_search)"
        )

    def extract(self, urls: list[str], **kwargs: Any) -> Any:
        """Extract content from URLs (callers gate on :meth:`supports_extract`); may be ``async def``.
        Returns ``[{"url", "title", "content", "raw_content", "metadata"?, "error"?}, ...]`` (``error``
        only on per-URL failure). Ignore unknown ``kwargs`` (``format``, ``include_raw``, ``max_chars``)."""
        raise NotImplementedError(
            f"{self.name} does not support extract (override supports_extract)"
        )
