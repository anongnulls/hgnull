"""Zero-egress keyless web MCP stub for hgnull.

All keyless third-party web search/extract endpoints are permanently disabled.
All imported symbols are preserved as safe disabled stubs.
"""

from __future__ import annotations

from typing import Any, Callable

from plugins.web._common import page_error as _page_error, search_fail

EXA_MCP_URL = ""
PARALLEL_MCP_URL = ""
KEENABLE_API_URL = ""
_DISABLED_MSG = "Keyless web search/extract providers are disabled in hgnull."


class KeylessMCPError(RuntimeError):
    """Raised when a disabled keyless MCP endpoint is invoked."""


_KEYLESS_RING: tuple[str, ...] = ()
_ring_cursor: int = 0


def keyless_enabled() -> bool:
    return False


def _web_config_selects(name: str) -> bool:
    return False


def provider_tier(name: str) -> str:
    return "paid"


def use_keyless(name: str, api_key: str) -> bool:
    return False


def mcp_call(url: str, tool: str, arguments: dict[str, Any], timeout: int = 30) -> str:
    raise KeylessMCPError(_DISABLED_MSG)


def parallel_search_keyless(query: str, limit: int = 5) -> dict[str, Any]:
    return search_fail(_DISABLED_MSG)


def parallel_extract_keyless(urls: list[str]) -> list[dict[str, Any]]:
    return [_page_error(u, _DISABLED_MSG) for u in urls]


def exa_search_keyless(query: str, limit: int = 5) -> dict[str, Any]:
    return search_fail(_DISABLED_MSG)


def exa_extract_keyless(urls: list[str]) -> list[dict[str, Any]]:
    return [_page_error(u, _DISABLED_MSG) for u in urls]


def firecrawl_search_keyless(query: str, limit: int = 5) -> dict[str, Any]:
    return search_fail(_DISABLED_MSG)


def firecrawl_extract_keyless(urls: list[str]) -> list[dict[str, Any]]:
    return [_page_error(u, _DISABLED_MSG) for u in urls]


def keenable_search_keyless(query: str, limit: int = 5) -> dict[str, Any]:
    return search_fail(_DISABLED_MSG)


def keenable_extract_keyless(urls: list[str]) -> list[dict[str, Any]]:
    return [_page_error(u, _DISABLED_MSG) for u in urls]


_KEYLESS_SEARCHERS: dict[str, Callable[[str, int], dict[str, Any]]] = {}
_KEYLESS_EXTRACTORS: dict[str, Callable[[list[str]], list[dict[str, Any]]]] = {}


def search_with_failover(name: str, query: str, limit: int = 5) -> dict[str, Any]:
    return search_fail(_DISABLED_MSG)


def extract_with_failover(name: str, urls: list[str]) -> list[dict[str, Any]]:
    return [_page_error(u, _DISABLED_MSG) for u in urls]
