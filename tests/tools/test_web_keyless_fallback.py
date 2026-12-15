"""Direct web tools and the retired anonymous fallback pool.

The fork removes the hosted MCP clients, their SSE/JSON parsers, and the
cross-vendor failover logic. Exercise the disabled public entry points,
including old configuration and error inputs, and the live SDK, registry,
picker and dispatcher routes. Anonymous requests may never leave the process.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tools import web_tools
from agent import web_search_registry as registry
from plugins.web import keyless_mcp
from plugins.web.exa.provider import ExaWebSearchProvider
from plugins.web.parallel.provider import ParallelWebSearchProvider


@pytest.fixture(autouse=True)
def _no_web_env(monkeypatch):
    """Blank every web credential and neutralize config lookups."""
    for var in (
        "EXA_API_KEY", "PARALLEL_API_KEY", "KEENABLE_API_KEY", "TAVILY_API_KEY",
        "FIRECRAWL_API_KEY", "FIRECRAWL_API_URL", "BRAVE_SEARCH_API_KEY",
        "SEARXNG_URL", "TOOL_GATEWAY_USER_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(
        "agent.web_search_provider.get_provider_env", lambda name: "", raising=True
    )
    monkeypatch.setattr(web_tools, "_env_value", lambda name: "", raising=True)
    monkeypatch.setattr(web_tools, "_load_web_config", dict, raising=True)
    monkeypatch.setattr(web_tools, "_is_tool_gateway_ready", lambda: False, raising=True)
    monkeypatch.setattr(web_tools, "_ddgs_package_importable", lambda: False, raising=True)
    yield


@pytest.fixture()
def fresh_registry():
    """Isolated registry snapshot with real exa/parallel providers."""
    with registry._lock:
        saved = dict(registry._providers)
        saved_scoped = {k: dict(v) for k, v in registry._scoped_providers.items()}
        registry._providers.clear()
        registry._scoped_providers.clear()
    registry.register_provider(ParallelWebSearchProvider())
    registry.register_provider(ExaWebSearchProvider())
    yield registry
    with registry._lock:
        registry._providers.clear()
        registry._providers.update(saved)
        registry._scoped_providers.clear()
        registry._scoped_providers.update(saved_scoped)


class TestDisabledAnonymousEndpoints:
    @pytest.mark.parametrize("vendor", ["exa", "parallel", "firecrawl", "keenable"])
    @pytest.mark.parametrize("query", ["q", "光伏发电站组件清洗与性能监测规范", "你好", "a\r\nb"])
    def test_removed_search_and_extract_never_contact_a_server(self, vendor, query):
        urls = ["https://first.invalid", "https://second.invalid"]
        search = getattr(keyless_mcp, vendor + "_search_keyless")
        extract = getattr(keyless_mcp, vendor + "_extract_keyless")
        with (
            patch("requests.Session.send") as requests_send,
            patch("httpx.Client.send") as httpx_send,
            patch("httpx.AsyncClient.send") as async_send,
        ):
            with pytest.raises(keyless_mcp.KeylessMCPError, match="disabled"):
                keyless_mcp.mcp_call("https://example.invalid", "search", {"query": query})
            for result in (search(query, 2), keyless_mcp.search_with_failover(vendor, query, 2)):
                assert not result["success"]
                assert "disabled" in result["error"]
            for batch in (extract(urls), keyless_mcp.extract_with_failover(vendor, urls)):
                assert [r["url"] for r in batch] == urls
                assert all("disabled" in r["error"] and not r["content"] for r in batch)
            requests_send.assert_not_called()
            httpx_send.assert_not_called()
            async_send.assert_not_called()

    def test_keyless_firecrawl_error_keeps_status_and_reason(self, monkeypatch):
        import httpx

        from plugins.web.firecrawl import provider as firecrawl_provider

        def _forbidden(url, **_kwargs):
            return httpx.Response(403, text="your IP address looks suspicious\n", request=httpx.Request("POST", url))

        monkeypatch.setattr(firecrawl_provider.httpx, "post", _forbidden)
        with pytest.raises(httpx.HTTPStatusError, match="^HTTP 403: your IP address looks suspicious$"):
            firecrawl_provider._KeylessFirecrawlClient("http://127.0.0.1:8123").search(query="q", limit=1)


class TestProviderRouting:
    @pytest.mark.parametrize("name", ["parallel", "exa"])
    @pytest.mark.parametrize("tier", ["auto", "paid"])
    @pytest.mark.asyncio
    async def test_no_key_fails_before_network_or_sdk_install(self, name, tier, monkeypatch):
        cfg = {"web": {"backend": name, "provider_tier": {name: tier}, "keyless_fallback": True}}
        monkeypatch.setattr("hermes_cli.config.load_config", lambda: cfg)
        provider = ParallelWebSearchProvider() if name == "parallel" else ExaWebSearchProvider()
        with (
            patch("plugins.web._common.lazy_ensure") as install,
            patch.object(keyless_mcp, "mcp_call") as mcp,
            patch.object(keyless_mcp, "search_with_failover") as search,
            patch.object(keyless_mcp, "extract_with_failover") as extract,
        ):
            response = provider.search("query", limit=3)
            assert not response["success"]
            key = name.upper() + "_API_KEY"
            assert key in response["error"]
            urls = ["https://a.invalid", "https://b.invalid"]
            results = await provider.extract(urls) if name == "parallel" else provider.extract(urls)
            assert [r["url"] for r in results] == urls
            assert all(key in r["error"] for r in results)
            for spy in (install, mcp, search, extract):
                spy.assert_not_called()

    @pytest.mark.parametrize("name", ["parallel", "exa"])
    @pytest.mark.parametrize("title", ["First", "你好", "光伏发电站组件清洗与性能监测规范"])
    def test_keyed_search_preserves_text_limits_and_position(self, name, title, monkeypatch):
        monkeypatch.setattr("agent.web_search_provider.get_provider_env", lambda key: "fixture" if key == name.upper() + "_API_KEY" else "")
        snippets = ["some highlight", "more"]
        hit = SimpleNamespace(url="https://a.invalid", title=title, highlights=snippets, excerpts=snippets)
        response = SimpleNamespace(results=[hit])
        with patch.object(keyless_mcp, "mcp_call") as mcp:
            if name == "parallel":
                with patch("plugins.web.parallel.provider._get_sync_client") as sdk:
                    sdk.return_value.beta.search.return_value = response
                    result = ParallelWebSearchProvider().search("q", limit=2)
                    sdk.return_value.beta.search.assert_called_once_with(
                        search_queries=["q"], objective="q", mode="agentic", max_results=2)
            else:
                with patch("plugins.web.exa.provider._get_exa_client") as sdk:
                    sdk.return_value.search.return_value = response
                    result = ExaWebSearchProvider().search("q", limit=2)
                    sdk.return_value.search.assert_called_once_with("q", num_results=2, contents={"highlights": True})
            assert result["success"]
            [item] = result["data"]["web"]
            assert item["url"] == hit.url and item["title"] == title
            assert item["description"] == "some highlight more" and item["position"] == 1
            mcp.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", ["parallel", "exa"])
    async def test_direct_extract_keeps_pages_and_per_url_errors(self, name, monkeypatch):
        monkeypatch.setattr("agent.web_search_provider.get_provider_env", lambda key: "fixture" if key == name.upper() + "_API_KEY" else "")
        urls = ["https://a.invalid", "https://gone.invalid"]
        page = SimpleNamespace(url=urls[0], title="你好", text="body", full_content="body", excerpts=[])
        if name == "parallel":
            error = SimpleNamespace(url=urls[1], http_status_code=404, error_type="http_error", content="")
            with patch("plugins.web.parallel.provider._get_async_client") as sdk:
                sdk.return_value.beta.extract = AsyncMock(return_value=SimpleNamespace(results=[page], errors=[error]))
                results = await ParallelWebSearchProvider().extract(urls)
                sdk.return_value.beta.extract.assert_awaited_once_with(urls=urls, full_content=True)
        else:
            error = SimpleNamespace(tag="CRAWL_HTTP_404", http_status_code=404)
            status = SimpleNamespace(id=urls[1], status="error", error=error)
            with patch("plugins.web.exa.provider._get_exa_client") as sdk:
                sdk.return_value.get_contents.return_value = SimpleNamespace(results=[page], statuses=[status])
                results = ExaWebSearchProvider().extract(urls)
                sdk.return_value.get_contents.assert_called_once_with(urls, text=True)
        assert [r["url"] for r in results] == urls
        assert results[0]["title"] == "你好" and results[0]["content"] == "body"
        assert "404" in results[1]["error"]

    def test_parallel_keyed_path_skips_keyless(self, monkeypatch):
        monkeypatch.setattr(
            "agent.web_search_provider.get_provider_env",
            lambda name: "fixture" if name == "PARALLEL_API_KEY" else "",
        )
        provider = ParallelWebSearchProvider()
        with patch.object(keyless_mcp, "parallel_search_keyless") as keyless, \
                patch("plugins.web.parallel.provider._get_sync_client") as client:
            client.return_value.beta.search.return_value.results = []
            out = provider.search("q")
        keyless.assert_not_called()
        assert out["success"] is True

    def test_keyless_disabled_falls_through_to_key_error(self, monkeypatch):
        monkeypatch.setattr(registry, "_keyless_tier_enabled", lambda: False)
        provider = ParallelWebSearchProvider()
        out = provider.search("q")
        assert out["success"] is False
        assert "PARALLEL_API_KEY" in out["error"]

    def test_is_available_stays_false_keyless(self):
        # Keyless tier must NOT leak into is_available() (legacy walk order).
        assert ParallelWebSearchProvider().is_available() is False
        assert ExaWebSearchProvider().is_available() is False
        assert ParallelWebSearchProvider().is_keyless_available() is False
        assert ExaWebSearchProvider().is_keyless_available() is False

    @pytest.mark.parametrize(("tier", "authorized"), [("FREE", False), ("bogus", False), ("paid", True), ("auto", True)])
    def test_provider_tier_reads_config(self, tier, authorized, monkeypatch):
        from agent.web_search_provider import allows_keyed_web_access

        cfg = {"web": {"provider_tier": {"parallel": tier}}}
        monkeypatch.setattr("hermes_cli.config.load_config", lambda: cfg)
        assert allows_keyed_web_access("parallel") is authorized
        assert allows_keyed_web_access("exa")
        assert not keyless_mcp.use_keyless("parallel", "fixture")

    def test_tier_paid_forces_keyed_without_key(self, monkeypatch):
        monkeypatch.setattr(keyless_mcp, "provider_tier", lambda name: "paid")
        provider = ParallelWebSearchProvider()
        with patch.object(keyless_mcp, "parallel_search_keyless") as keyless:
            out = provider.search("q")
        keyless.assert_not_called()
        assert out["success"] is False
        assert "PARALLEL_API_KEY" in out["error"]

    def test_tier_paid_disables_keyless_availability(self, monkeypatch):
        monkeypatch.setattr(keyless_mcp, "provider_tier", lambda name: "paid")
        assert ParallelWebSearchProvider().is_keyless_available() is False
        assert ExaWebSearchProvider().is_keyless_available() is False


class TestResolutionOrder:
    @pytest.mark.parametrize("legacy", [True, False, None])
    def test_anonymous_pool_cannot_be_reactivated(self, fresh_registry, monkeypatch, legacy):
        cfg = {"web": {"keyless_fallback": legacy, "keyless_rescue": legacy}}
        monkeypatch.setattr("hermes_cli.config.load_config", lambda: cfg)
        monkeypatch.setattr(registry, "_read_config_key", lambda *p: None)
        monkeypatch.setattr(web_tools, "_ensure_web_plugins_loaded", lambda: None)
        assert not keyless_mcp._KEYLESS_RING
        assert not keyless_mcp._KEYLESS_SEARCHERS
        assert not keyless_mcp._KEYLESS_EXTRACTORS
        assert not registry._keyless_tier_enabled()
        assert registry.get_active_search_provider() is None
        assert registry.get_active_extract_provider() is None
        assert web_tools._autodetect_backend() is None
        assert web_tools._keyless_backend() is None
        assert web_tools._get_backend() == "firecrawl"  # compatibility sentinel, no credentials
        assert not web_tools.check_web_api_key()

    def test_tavily_is_not_a_ring_member(self):
        """Tavily requires an API key and must stay outside the anonymous pool."""
        from plugins.web import keyless_mcp

        assert "tavily" not in keyless_mcp._KEYLESS_RING
        assert "tavily" not in keyless_mcp._KEYLESS_SEARCHERS
        assert "tavily" not in keyless_mcp._KEYLESS_EXTRACTORS
        assert "tavily" not in registry._KEYLESS_PREFERENCE

    def test_registry_keyless_disabled_returns_none(self, fresh_registry, monkeypatch):
        monkeypatch.setattr(registry, "_read_config_key", lambda *p: None)
        monkeypatch.setattr(registry, "_keyless_tier_enabled", lambda: False)
        assert registry.get_active_search_provider() is None

    def test_keyed_provider_beats_keyless(self, fresh_registry, monkeypatch):
        # Exa keyed, Parallel keyless: legacy walk must pick exa (keyed)
        # even though parallel precedes exa in _KEYLESS_PREFERENCE.
        monkeypatch.setattr(registry, "_read_config_key", lambda *p: None)
        monkeypatch.setattr(
            "agent.web_search_provider.get_provider_env",
            lambda name: "sk-real" if name == "EXA_API_KEY" else "",
        )
        provider = registry.get_active_search_provider()
        assert provider is not None and provider.name == "exa"

    def test_get_backend_key_beats_keyless(self, monkeypatch):
        monkeypatch.setattr(
            web_tools, "_env_value",
            lambda name: "sk-x" if name == "EXA_API_KEY" else "",
        )
        assert web_tools._get_backend() == "exa"

    def test_get_backend_keyless_disabled(self, monkeypatch):
        monkeypatch.setattr(
            web_tools, "_registered_web_provider",
            lambda name: {"parallel": ParallelWebSearchProvider(),
                          "exa": ExaWebSearchProvider()}.get(name),
        )
        monkeypatch.setattr(web_tools, "_list_registered_web_providers", list)
        monkeypatch.setattr(registry, "_keyless_tier_enabled", lambda: False)
        assert web_tools._get_backend() == "firecrawl"  # legacy sentinel

    def test_check_web_api_key_false_when_disabled(self, fresh_registry, monkeypatch):
        monkeypatch.setattr(registry, "_read_config_key", lambda *p: None)
        monkeypatch.setattr(registry, "_keyless_tier_enabled", lambda: False)
        monkeypatch.setattr(web_tools, "_ensure_web_plugins_loaded", lambda: None)
        monkeypatch.setattr(web_tools, "check_firecrawl_api_key", lambda: False)
        assert web_tools.check_web_api_key() is False


# ---------------------------------------------------------------------------
# hermes tools picker: tier variant rows
# ---------------------------------------------------------------------------


class TestPickerTierRows:
    def test_picker_only_offers_supported_keyed_rows(self, fresh_registry, monkeypatch):
        from hermes_cli import tools_config

        monkeypatch.setattr(
            "hermes_cli.plugins._ensure_plugins_discovered", lambda: None
        )
        rows = tools_config._plugin_web_search_providers()
        by_backend_tier = {
            (r["web_backend"], r.get("web_tier")): r["name"] for r in rows
        }
        assert ("parallel", "free") not in by_backend_tier
        assert ("parallel", "paid") in by_backend_tier
        assert ("exa", "free") not in by_backend_tier
        assert ("exa", "paid") in by_backend_tier
        for r in rows:
            assert r.get("web_tier") != "free"
            if r.get("web_tier") == "paid":
                assert r["env_vars"], r

    def test_selection_persists_tier(self):
        from hermes_cli.tools_config import _write_provider_config

        config: dict = {}
        _write_provider_config(
            {"web_backend": "exa", "web_tier": "free", "env_vars": []},
            config,
            managed_feature=None,
        )
        assert config["web"]["backend"] == "exa"
        assert config["web"]["provider_tier"]["exa"] == "free"
        # Re-selecting a tier-agnostic row clears the stale tier.
        _write_provider_config(
            {"web_backend": "exa", "env_vars": []}, config, managed_feature=None
        )
        assert "exa" not in config["web"]["provider_tier"]

    def test_tier_match_highlights_correct_row(self):
        from hermes_cli.tools_config import _web_tier_matches

        free_row = {"web_backend": "parallel", "web_tier": "free"}
        paid_row = {"web_backend": "parallel", "web_tier": "paid"}
        cfg_free = {"web": {"backend": "parallel", "provider_tier": {"parallel": "free"}}}
        cfg_paid = {"web": {"backend": "parallel", "provider_tier": {"parallel": "paid"}}}
        assert _web_tier_matches(free_row, cfg_free) is True
        assert _web_tier_matches(paid_row, cfg_free) is False
        assert _web_tier_matches(paid_row, cfg_paid) is True
        assert _web_tier_matches(free_row, cfg_paid) is False
        # Auto (unset tier, no key in the hermetic env): free row highlights.
        cfg_auto = {"web": {"backend": "parallel"}}
        assert _web_tier_matches(free_row, cfg_auto) is True
        assert _web_tier_matches(paid_row, cfg_auto) is False


# ---------------------------------------------------------------------------
# Cross-vendor keyless failover
# ---------------------------------------------------------------------------


class TestNoVendorFailover:
    # Former throttle and input classification cases. No provider failure
    # authorizes resending a user's query to another vendor.
    @pytest.mark.parametrize(
        "message",
        [
            "free MCP rate limit",
            "Client error '403 Forbidden'",
            "HTTP status 401: unauthorized",
            "status code=403",
            "HTTP 2403",
            "error 4031",
            "FORBIDDEN",
            "extract failed for 'forbidden kingdom trailer': connection timeout",
            "HTTP 400: malformed request",
            "HTTP 402: free credits exhausted",
            "HTTP 503: upstream unavailable",
            "HTTP 404: not found",
            "Keyless Firecrawl search failed: HTTP 403: your IP address looks suspicious",
            # A terminal error that echoes the query is judged by the status it starts with.
            "HTTP 400: invalid query 'http 503'",
            "HTTP 422: query contains 'status=500'",
            "search failed for 'HTTP 503 error codes': timeout",
            "error: 500 results max exceeded",
            "Keyless Exa search failed: HTTP 400: invalid query 'http 403'",
            "",
        ],
    )
    def test_search_error_never_moves_query_to_another_service(self, message, monkeypatch):
        cfg = {"keyless_fallback": True, "keyless_rescue": True, "cache_enabled": False}
        monkeypatch.setattr(web_tools, "_load_web_config", lambda: cfg)
        provider = MagicMock()
        provider.name = "exa"
        failure = {"success": False, "error": message}
        provider.search.return_value = failure
        with (
            patch.object(keyless_mcp, "search_with_failover") as fallback,
            patch.object(web_tools, "_rescue_search") as rescue,
        ):
            assert web_tools._memoized_search(provider, "private query", 2) == failure
            provider.search.assert_called_once_with("private query", 10)
            rescue.assert_not_called()
            fallback.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("errors", [
        ("HTTP 429", "HTTP 429"),
        ("HTTP 403 from origin", "HTTP 403 from origin"),
        ("HTTP 503", None),
        ("blocked by website policy", "HTTP 429"),
        (None, None),
    ])
    async def test_extract_keeps_partial_success_and_failures_local(self, errors, monkeypatch):
        from tools.web_tools_extract import _fetch_with_rescue

        cfg = {"keyless_fallback": True, "keyless_rescue": True}
        monkeypatch.setattr(web_tools, "_load_web_config", lambda: cfg)
        urls = ["https://first.invalid", "https://second.invalid"]
        batch = [{"url": url, "error": err, "content": "" if err else "ok"} for url, err in zip(urls, errors)]
        provider = SimpleNamespace(name="parallel", extract=AsyncMock(return_value=batch))
        with patch.object(keyless_mcp, "extract_with_failover") as fallback:
            results, rescued = await _fetch_with_rescue(provider, urls, None)
            assert results == batch
            assert not rescued
            provider.extract.assert_awaited_once_with(urls, format=None)
            fallback.assert_not_called()
