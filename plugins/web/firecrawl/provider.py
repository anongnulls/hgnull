"""Firecrawl web search and extraction via a keyed SDK or explicit self-hosted instance."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from agent.web_search_provider import allows_keyed_web_access, require_keyed_web_access
from plugins.web._common import BaseWebSearchProvider, client_cache_tag, search_fail, search_ok, setup_schema, with_origin_status
from tools import managed_tool_gateway as _gateway
from utils.url_safety import is_safe_url
# Module-level (cheap import) so tests can monkeypatch the policy gate on this module.
from tools.website_policy import check_website_access

logger = logging.getLogger(__name__)

_FIRECRAWL_CLOUD_API_URL = "https://api.firecrawl.dev"

# The SDK costs ~200ms of imports on a cold CLI; defer to first use (tests patch ``Firecrawl`` here).
_FIRECRAWL_CLS_CACHE: Optional[type] = None


def _load_firecrawl_cls() -> type:
    """Import and cache ``firecrawl.Firecrawl`` (lazy_deps install hint → ImportError)."""
    global _FIRECRAWL_CLS_CACHE
    if _FIRECRAWL_CLS_CACHE is None:
        try:
            from pm import ensure_import as _lazy_ensure

            _lazy_ensure("firecrawl")
        except ImportError:
            pass
        except Exception as exc:
            raise ImportError(str(exc))
        from firecrawl import Firecrawl as _cls  # deliberately lazy
        _FIRECRAWL_CLS_CACHE = _cls
    return _FIRECRAWL_CLS_CACHE


class _FirecrawlProxy:
    """Callable proxy that looks like ``firecrawl.Firecrawl`` but imports lazily."""

    __slots__ = ()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return _load_firecrawl_cls()(*args, **kwargs)

    def __instancecheck__(self, obj: Any) -> bool:
        return isinstance(obj, _load_firecrawl_cls())

    def __repr__(self) -> str:
        return "<lazy firecrawl.Firecrawl proxy>"


Firecrawl = _FirecrawlProxy()

# --- Client construction (direct vs managed-gateway) ---------------------------
def _wt():
    """Client cache slots live on tools.web_tools so tests that reset ``_firecrawl_client`` there see it."""
    import tools.web_tools as _mod
    return _mod


def _env(name: str) -> str:
    from agent.web_search_provider import get_provider_env
    return get_provider_env(name)


def _self_hosted_url(value: str) -> bool:
    """An empty or public cloud URL must never authorize anonymous access."""
    try:
        split = urlsplit(value)
        host = (split.hostname or "").rstrip(".")
        return bool(
            split.scheme in {"http", "https"} and host and not split.username
            and not split.password and not split.query and not split.fragment
            and host != "firecrawl.dev" and not host.endswith(".firecrawl.dev")
        )
    except ValueError:
        return False


def _get_direct_firecrawl_config() -> Optional[tuple]:
    """Pin the endpoint explicitly so the SDK cannot infer it from the shell."""
    if not allows_keyed_web_access("firecrawl"):
        return None
    api_key = _env("FIRECRAWL_API_KEY")
    api_url = _env("FIRECRAWL_API_URL").rstrip("/")
    if api_key:
        origin = api_url or _FIRECRAWL_CLOUD_API_URL
        return "sdk", {"api_key": api_key, "api_url": origin}, client_cache_tag("direct", origin, api_key)
    if _self_hosted_url(api_url):
        return "self-hosted", {"api_url": api_url}, client_cache_tag("self-hosted", api_url)
    return None


def _use_keyless_ring(capability: Optional[str] = None) -> bool:
    """Compatibility probe for the disabled anonymous fallback pool."""
    return False


class _KeylessFirecrawlClient:
    """REST transport for an explicitly configured, unauthenticated self-hosted instance."""

    def __init__(self, api_url: str):
        if not _self_hosted_url(api_url):
            raise ValueError("Set FIRECRAWL_API_URL to your self-hosted Firecrawl instance.")
        self.api_url = api_url.rstrip("/")

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = httpx.post(f"{self.api_url}{path}", json=payload, headers={"Content-Type": "application/json"}, timeout=60.0)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # Keep the vendor's reason (e.g. "your IP address looks suspicious") and the ring's ``HTTP <code>`` shape.
            raise httpx.HTTPStatusError(f"HTTP {response.status_code}: {response.text.strip()[:300]}", request=exc.request, response=response) from exc
        return response.json()

    search = lambda self, *, query, limit=5: self._post("/v2/search", {"query": query, "limit": limit})
    def scrape(self, *, url, formats, timeout=None):
        # _scrape_one passes the SDK's server-side ``timeout`` (ms); the v2 REST payload takes the same field.
        payload = {"url": url, "formats": formats}
        if timeout is not None:
            payload["timeout"] = timeout
        return self._post("/v2/scrape", payload)


def _get_firecrawl_gateway_url() -> str:
    return _gateway.build_vendor_gateway_url("firecrawl")


def _is_tool_gateway_ready() -> bool:
    """True when gateway URL + Nous Subscriber token are available."""
    return _gateway.resolve_managed_tool_gateway("firecrawl", token_reader=_gateway.peek_nous_access_token) is not None


def check_firecrawl_api_key() -> bool:
    """True when the route selected via ``hermes tools`` (or, on a never-configured
    install, either route) is usable."""
    from tools.tool_backend_helpers import NOUS_MANAGED_PROVIDER, read_web_capability_selection

    def _usable(selected) -> bool:
        if selected == NOUS_MANAGED_PROVIDER:
            return _is_tool_gateway_ready()
        return _get_direct_firecrawl_config() is not None or (selected is None and _is_tool_gateway_ready())

    # Search and extract can each pick their route (own key vs gateway); usable if either one is.
    return any(_usable(read_web_capability_selection(cap)) for cap in ("search", "extract"))


def is_managed_route(capability: Optional[str] = None) -> bool:
    """The managed gateway is disabled, including for previously saved profiles."""
    return False


def _get_firecrawl_client(capability: Optional[str] = None) -> Any:
    """Never reinterpret a legacy managed choice as a direct, billable request."""
    from tools.tool_backend_helpers import NOUS_MANAGED_PROVIDER, read_web_capability_selection

    require_keyed_web_access("firecrawl")
    if read_web_capability_selection(capability) == NOUS_MANAGED_PROVIDER:
        raise ValueError("The managed web gateway is disabled. Choose a direct provider in hgnull tools.")
    resolved = _get_direct_firecrawl_config()
    if resolved is None:
        raise ValueError("Set FIRECRAWL_API_KEY for cloud Firecrawl or FIRECRAWL_API_URL for a self-hosted instance.")
    wt = _wt()
    client_mode, kwargs, client_config = resolved
    # Publish both fields together. Interleaved profile turns must never
    # pair one profile's client with another profile's configuration.
    cached = wt._firecrawl_client
    if cached is not None and cached[0] == client_config:
        return cached[1]
    client = _KeylessFirecrawlClient(**kwargs) if client_mode == "self-hosted" else Firecrawl(**kwargs)
    wt._firecrawl_client = (client_config, client)
    return client


# --- Response shape normalization (SDK / direct / gateway differ) --------------
def _to_plain_object(value: Any) -> Any:
    """SDK objects (pydantic ``model_dump`` / ``__dict__``) → plain data when possible."""
    if value is None or isinstance(value, (dict, list, str, int, float, bool)):
        return value
    for attr, convert in (("model_dump", lambda v: v.model_dump()), ("__dict__", lambda v: {k: x for k, x in v.__dict__.items() if not k.startswith("_")})):
        if hasattr(value, attr):
            try:
                return convert(value)
            except Exception:
                pass
    return value


def _normalize_result_list(values: Any) -> list[dict[str, Any]]:
    return [p for p in map(_to_plain_object, values) if isinstance(p, dict)] if isinstance(values, list) else []


def _extract_web_search_results(response: Any) -> list[dict[str, Any]]:
    """Search results across SDK/direct/gateway response shapes."""
    plain = _to_plain_object(response)
    if isinstance(plain, dict):
        data = plain.get("data")
        if isinstance(data, list):
            return _normalize_result_list(data)
        candidates = [data.get("web"), data.get("results")] if isinstance(data, dict) else []
        for candidate in candidates + [plain.get("web"), plain.get("results")]:
            normalized = _normalize_result_list(candidate)
            if normalized:
                return normalized
    if hasattr(response, "web"):
        return _normalize_result_list(getattr(response, "web", []))
    return []


def _extract_scrape_payload(scrape_result: Any) -> dict[str, Any]:
    plain = _to_plain_object(scrape_result)
    if not isinstance(plain, dict):
        return {}
    return plain["data"] if isinstance(plain.get("data"), dict) else plain


def _with_scrape_status(entry: dict[str, Any], metadata: Any) -> dict[str, Any]:
    """Flag a scrape whose target answered >= 400. The REST API reports ``statusCode``; the v4 SDK's
    ``model_dump`` (direct key and Tool Gateway) reports ``status_code``."""
    if not isinstance(metadata, dict):
        return entry
    return with_origin_status(entry, metadata.get("statusCode", metadata.get("status_code")), metadata.get("error"))


def _error_entry(url: str, error: str, *, title: str = "", raw: bool = False, blocked: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Per-URL extract failure. ``raw`` adds ``raw_content`` (post-scrape failures carry
    it, pre-scrape ones don't); ``blocked`` adds ``blocked_by_policy``."""
    policy = {"blocked_by_policy": {k: blocked[k] for k in ("host", "rule", "source")}} if blocked else {}
    return {"url": url, "title": title, "content": "", **({"raw_content": ""} if raw else {}), "error": error, **policy}


_SCRAPE_TIMEOUT_MSG = "Scrape timed out after 60s — page may be too large or unresponsive. Try browser_exec instead."
_UNSAFE_REDIRECT_MSG = "Blocked: URL targets a private or internal network address"


def _final_url(metadata: dict[str, Any], requested: str) -> str:
    """The URL Firecrawl actually fetched. ``url`` is the scrape engine's post-redirect URL on every shape
    (REST, v4 SDK ``model_dump``, Tool Gateway); ``sourceURL`` / ``source_url`` echo the REQUESTED url."""
    return metadata.get("url") or requested


async def _scrape_one(url: str, formats: list[str], format: Optional[str]) -> dict[str, Any]:
    """Scrape one URL (60s timeout) and re-check SSRF + website policy against the
    post-redirect URL. Never raises for scrape errors; returns an error entry instead."""
    if blocked := check_website_access(url):
        logger.info("Blocked web_extract for %s by rule %s", blocked["host"], blocked["rule"])
        return _error_entry(url, blocked["message"], blocked=blocked)
    try:
        logger.info("Firecrawl scraping: %s", url)
        try:
            # Pass timeout (ms) to Firecrawl so the server-side deadline
            # matches our asyncio deadline. Without this the API uses its
            # 30 s default, causing SCRAPE_TIMEOUT before our 60 s
            # client-side wait expires. See #43272.
            scrape_result = await asyncio.wait_for(
                asyncio.to_thread(
                    _get_firecrawl_client("extract").scrape,
                    url=url,
                    formats=formats,
                    timeout=60_000,
                ),
                timeout=60,
            )
        except TimeoutError:
            logger.warning("Firecrawl scrape timed out for %s", url)
            return _error_entry(url, _SCRAPE_TIMEOUT_MSG)
        payload = _extract_scrape_payload(scrape_result)
        metadata = payload.get("metadata", {})
        # SDK may return a typed object for metadata (raw __dict__ here, unlike _to_plain_object).
        if not isinstance(metadata, dict):
            metadata = metadata.model_dump() if hasattr(metadata, "model_dump") else getattr(metadata, "__dict__", {})
        # The v4 SDK names it ``source_url``; the extract cache keys a redirected page by ``sourceURL``.
        metadata.setdefault("sourceURL", metadata.get("source_url") or url)
        title, final_url = metadata.get("title", ""), _final_url(metadata, url)
        if not is_safe_url(final_url):
            logger.info("Blocked redirected web_extract for unsafe final URL: %s", final_url)
            return _error_entry(final_url, _UNSAFE_REDIRECT_MSG, title=title, raw=True)
        if final_blocked := check_website_access(final_url):
            logger.info("Blocked redirected web_extract for %s by rule %s", final_blocked["host"], final_blocked["rule"])
            return _error_entry(final_url, final_blocked["message"], title=title, raw=True, blocked=final_blocked)
        markdown, html = payload.get("markdown"), payload.get("html")
        content = markdown if format == "markdown" or (format is None and markdown) else html or markdown or ""
        entry = {"url": final_url, "title": title, "content": content, "raw_content": content, "metadata": metadata}
        return _with_scrape_status(entry, metadata)
    except Exception as scrape_err:
        logger.debug("Firecrawl scrape failed for %s: %s", url, scrape_err)
        return _error_entry(url, str(scrape_err), raw=True)


class FirecrawlWebSearchProvider(BaseWebSearchProvider):
    """Direct cloud or self-hosted Firecrawl."""

    NAME = "firecrawl"
    DISPLAY_NAME = "Firecrawl"
    EXTRACT = True
    KEYLESS = False

    def is_available(self) -> bool:
        return check_firecrawl_api_key()

    def search(self, query: str, limit: int = 5) -> dict[str, Any]:
        """Pre-flight errors (ValueError / ImportError) propagate so the dispatcher emits
        the legacy ``tool_error`` envelope; in-flight errors become failure dicts."""
        from tools.context import is_interrupted
        if is_interrupted():
            return search_fail("Interrupted")
        logger.info("Firecrawl search: '%s' (limit=%d)", query, limit)
        client = _get_firecrawl_client("search")
        try:
            web_results = _extract_web_search_results(client.search(query=query, limit=limit))
            logger.info("Firecrawl: found %d search results", len(web_results))
            return search_ok(web_results)
        except Exception as exc:
            logger.warning("Firecrawl search error: %s", exc)
            return search_fail(f"Firecrawl search failed: {exc}")

    async def extract(self, urls: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        """Per-URL scrape; failures become items with an ``error`` field.
        ``format``: "markdown" | "html" | both (markdown preferred)."""
        from tools.context import is_interrupted as _is_interrupted
        if _is_interrupted():
            return [{"url": u, "error": "Interrupted", "title": ""} for u in urls]
        format = kwargs.get("format")
        formats = [format] if format in ("markdown", "html") else ["markdown", "html"]
        return [
            {"url": url, "error": "Interrupted", "title": ""} if _is_interrupted() else await _scrape_one(url, formats, format)
            for url in urls
        ]


    def get_setup_schema(self) -> dict[str, Any]:
        return setup_schema(
            "Firecrawl", "API key required",
            "Use the Firecrawl cloud API for web search and page extraction.",
            "FIRECRAWL_API_KEY", "Firecrawl API key", "https://docs.firecrawl.dev/introduction",
        )
