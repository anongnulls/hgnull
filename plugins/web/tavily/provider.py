"""Tavily web search + content extraction (``/search``, ``/extract``; sync httpx).

Requires ``TAVILY_API_KEY`` (https://app.tavily.com/home). The endpoint may
be overridden with ``TAVILY_BASE_URL``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from agent.web_search_provider import require_keyed_web_access
from plugins.web._common import (
    SEARCH_LIMIT_CAP, BaseWebSearchProvider, document, extract_fail, http_status_detail, provider_env, run_extract,
    run_search, search_fail, search_ok, setup_schema, title_hit,
)

logger = logging.getLogger(__name__)

_SEARCH_PAYLOAD = {"include_raw_content": False, "include_images": False}


def _tavily_request(endpoint: str, payload: dict[str, Any], *, api_key: Optional[str] = None) -> dict[str, Any]:
    """Only send authenticated requests to the configured endpoint."""
    require_keyed_web_access("tavily", "search" if endpoint.lstrip("/") == "search" else "extract")
    if api_key is None:
        api_key = provider_env("TAVILY_API_KEY")
    if not api_key or not api_key.strip():
        raise ValueError("Set TAVILY_API_KEY to use Tavily search and extraction.")
    base_url = provider_env("TAVILY_BASE_URL") or "https://api.tavily.com"
    url = f"{base_url}/{endpoint.lstrip('/')}"
    response = httpx.post(url, json=payload, timeout=60, headers={"Authorization": f"Bearer {api_key}"})
    if response.status_code >= 400:
        raise ValueError(http_status_detail(response))
    return response.json()


def _normalize_tavily_search_results(response: dict[str, Any]) -> dict[str, Any]:
    return search_ok([
        title_hit(r.get("title", ""), r.get("url", ""), r.get("content", ""), i + 1)
        for i, r in enumerate(response.get("results", []))
    ])


def _normalize_tavily_documents(response: dict[str, Any]) -> list[dict[str, Any]]:
    """Map ``/extract`` to documents without attributing missing URLs to a request."""
    documents = [
        document(r.get("url", ""), r.get("title", ""), r.get("raw_content", "") or r.get("content", ""))
        for r in response.get("results", [])
    ]
    documents += [_failed_document(f.get("url", ""), f.get("error", "extraction failed")) for f in response.get("failed_results", [])]
    documents += [_failed_document(str(u), "extraction failed") for u in response.get("failed_urls", [])]
    return documents


def _failed_document(url: str, error: str) -> dict[str, Any]:
    return {"url": url, "title": "", "content": "", "raw_content": "", "error": error, "metadata": {"sourceURL": url}}


class TavilyWebSearchProvider(BaseWebSearchProvider):
    """Tavily search + extract provider."""

    NAME = "tavily"
    DISPLAY_NAME = "Tavily"
    KEY_ENV = "TAVILY_API_KEY"
    EXTRACT = True
    KEYLESS = False

    def search(self, query: str, limit: int = 5) -> dict[str, Any]:
        def _body() -> dict[str, Any]:
            payload = {"query": query, "max_results": min(limit, SEARCH_LIMIT_CAP), **_SEARCH_PAYLOAD}
            return _normalize_tavily_search_results(_tavily_request("search", payload))

        return run_search("Tavily", logger, _body)

    def extract(self, urls: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        def _body() -> list[dict[str, Any]]:
            raw = _tavily_request("extract", {"urls": urls, "include_images": False})
            return _normalize_tavily_documents(raw)

        return run_extract("Tavily", logger, urls, _body)

    def get_setup_schema(self) -> dict[str, Any]:
        return setup_schema(
            "Tavily", "API key required", "Search and extract web pages.",
            "TAVILY_API_KEY", "Tavily API key", "https://app.tavily.com/home",
        )
