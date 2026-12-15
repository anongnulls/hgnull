"""Legacy free-only profiles must never silently use saved provider keys."""

from unittest.mock import patch

import pytest

from plugins.web.exa.provider import ExaWebSearchProvider
from plugins.web.firecrawl.provider import FirecrawlWebSearchProvider
from plugins.web.keenable.provider import KeenableWebSearchProvider
from plugins.web.parallel.provider import ParallelWebSearchProvider
from plugins.web.perplexity.provider import PerplexityWebSearchProvider
from plugins.web.tavily.provider import TavilyWebSearchProvider


@pytest.mark.parametrize("provider", [
    ExaWebSearchProvider(), ParallelWebSearchProvider(), TavilyWebSearchProvider(),
    FirecrawlWebSearchProvider(), KeenableWebSearchProvider(), PerplexityWebSearchProvider(),
])
@pytest.mark.asyncio
async def test_free_only_blocks_keyed_requests(provider, monkeypatch):
    import inspect

    from tools.web_tools import _is_backend_available, _autodetect_backend

    name = provider.name
    key = f"{name.upper()}_API_KEY"
    monkeypatch.setattr("hermes_cli.config.get_env_value", {key: "fixture"}.get)
    cfg = {"web": {"provider_tier": {name: " FREE "}}}
    with (
        patch("hermes_cli.config.load_config", return_value=cfg),
        patch("plugins.web.exa.provider._get_exa_client") as exa,
        patch("plugins.web.parallel.provider._client") as parallel,
        patch("plugins.web.firecrawl.provider.Firecrawl") as firecrawl,
        patch("httpx.post") as tavily,
        patch("requests.post") as keenable,
        patch("requests.get") as fetch,
    ):
        assert not provider.is_available()
        assert not _is_backend_available(name)
        assert _autodetect_backend() != name
        assert (provider.get_setup_schema() or {}).get("web_tier") != "free"
        if name == "firecrawl":
            with pytest.raises(ValueError, match="provider_tier"):
                provider.search("query")
        else:
            assert "provider_tier" in provider.search("query")["error"]
        result = provider.extract(["https://example.invalid"])
        if inspect.isawaitable(result):
            result = await result
        assert "provider_tier" in result[0]["error"]
        for call in (exa, parallel, firecrawl, tavily, keenable, fetch):
            call.assert_not_called()


def test_tavily_picker_requires_key_even_when_selected():
    from hermes_cli.tools_config_providers import _web_backend_active

    row = TavilyWebSearchProvider().get_setup_schema()
    row.update(web_backend="tavily", web_search_plugin_name="tavily")
    config = {"web": {"backend": "tavily"}}
    with patch("hermes_cli.tools_config._provider_env_ready", return_value=False):
        assert not _web_backend_active(row, config)
    with patch("hermes_cli.tools_config._provider_env_ready", return_value=True):
        assert _web_backend_active(row, config)
        config["web"]["provider_tier"] = {"tavily": "free"}
        assert not _web_backend_active(row, config)


def test_web_key_and_endpoint_use_same_profile(tmp_path, monkeypatch):
    from agent.secret_scope import reset_secret_scope, set_secret_scope
    from agent.web_search_provider import get_provider_env
    from tools.web_tools import _is_backend_available

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.delenv("HGNULL_ALLOW_AMBIENT_AUTH", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "host-fixture")
    monkeypatch.setenv("TAVILY_BASE_URL", "https://host.invalid")
    provider = TavilyWebSearchProvider()
    with patch("httpx.post") as post:
        assert not provider.is_available() and not _is_backend_available("tavily")
        assert not provider.search("query")["success"]
        post.assert_not_called()
        (tmp_path / ".env").write_text("TAVILY_API_KEY=profile-fixture\n")
        assert provider.is_available() and _is_backend_available("tavily")
        assert not get_provider_env("TAVILY_BASE_URL")
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"results": []}
        assert provider.search("query")["success"]
        assert post.call_args.args[0] == "https://api.tavily.com/search"
        assert post.call_args.kwargs["headers"] == {"Authorization": "Bearer profile-fixture"}

        # A scoped miss cannot reactivate the launch profile's key.
        token = set_secret_scope({"TAVILY_BASE_URL": "https://scoped.invalid"})
        try:
            assert not provider.is_available() and not _is_backend_available("tavily")
            assert not provider.search("query")["success"]
        finally:
            reset_secret_scope(token)
        assert post.call_count == 1
        monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
        assert get_provider_env("TAVILY_BASE_URL") == "https://host.invalid"


@pytest.mark.parametrize("key", [
    "TAVILY_API_KEY", "TAVILY_BASE_URL", "PERPLEXITY_API_KEY", "PERPLEXITY_BASE_URL",
    "EXA_API_KEY", "PARALLEL_API_KEY", "SEARXNG_URL", "BRAVE_SEARCH_API_KEY",
    "FIRECRAWL_API_KEY", "FIRECRAWL_API_URL",
])
def test_web_credential_opt_in(key, monkeypatch, tmp_path):
    from tools.web_tools import _env_value

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setenv(key, "fixture")
    monkeypatch.delenv("HGNULL_ALLOW_AMBIENT_AUTH", raising=False)
    assert not _env_value(key)
    monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
    assert _env_value(key) == "fixture"


def test_free_only_blocks_search_only_and_native_web_providers():
    from agent.transports.codex import _openai_prefers_native_web_search, _xai_prefers_native_web_search
    from plugins.web.brave_free.provider import BraveFreeWebSearchProvider
    from plugins.web.xai.provider import XAIWebSearchProvider

    config = {"web": {"provider_tier": {"xai": "free", "brave-free": "free", "openai-native": "free"}}}
    with (
        patch("hermes_cli.config.load_config", return_value=config),
        patch("hermes_cli.config.get_env_value", return_value="fixture"),
        patch("plugins.web.xai.provider.resolve_xai_http_credentials") as creds,
        patch("plugins.web.brave_free.provider.http_get_json") as fetch,
    ):
        for provider in [XAIWebSearchProvider(), BraveFreeWebSearchProvider()]:
            assert not provider.is_available()
            assert "provider_tier" in provider.search("query")["error"]
        assert not _xai_prefers_native_web_search()
        assert not _openai_prefers_native_web_search()
        creds.assert_not_called()
        fetch.assert_not_called()


def test_ddgs_worker_does_not_inherit_host_modules(monkeypatch, tmp_path):
    from plugins.web.ddgs import provider

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "host-modules"))
    monkeypatch.setenv("TAVILY_API_KEY", "fixture")
    with patch("subprocess.Popen", side_effect=RuntimeError("captured")) as spawn:
        with patch("hgnull_hardening.is_strict_egress_enabled", return_value=True):
            with pytest.raises(PermissionError):
                provider._run_ddgs_search_bounded("fixture", 1)
            spawn.assert_not_called()
        with patch("hgnull_hardening.is_strict_egress_enabled", return_value=False):
            with pytest.raises(RuntimeError, match="captured"):
                provider._run_ddgs_search_bounded("fixture", 1)
        env = spawn.call_args.kwargs["env"]
        assert "TAVILY_API_KEY" not in env
        assert env["PYTHONPATH"] == provider._plugins_path_entry()
        assert env["PYTHONNOUSERSITE"] == "1"
        assert spawn.call_args.kwargs["cwd"] == env["HOME"]


def test_web_cache_partition_and_ambiguous_scopes(tmp_path, monkeypatch):
    from agent.secret_scope import reset_secret_scope, set_secret_scope
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    from tools.web_result_cache import SearchMemo, extract_cache_get, extract_cache_put

    monkeypatch.setattr("tools.web_result_cache._web_config", dict)
    memo = SearchMemo()
    page = "https://example.invalid/page"
    query = "same private query"
    profile_a, profile_b = tmp_path / "a", tmp_path / "b"
    for home in (profile_a, profile_b):
        home.mkdir()
    monkeypatch.setenv("HGNULL_HOME", str(profile_a))
    memo.store("exa", query, 2, {"success": True, "owner": "a"})
    assert extract_cache_put(page, "a")
    lock_a = memo.flight_lock("exa", query, 2)
    token = set_hermes_home_override(profile_b)
    try:
        assert memo.lookup("exa", query, 2) is None
        assert memo.flight_lock("exa", query, 2) is not lock_a
        assert extract_cache_get(page) is None
        memo.store("exa", query, 2, {"success": True, "owner": "b"})
        assert memo.lookup("exa", query, 2)["owner"] == "b"
        assert extract_cache_put(page, "b")
    finally:
        reset_hermes_home_override(token)
    for stamp in (None, str(profile_b)):
        token = set_secret_scope({"EXA_API_KEY": "scope-fixture"}, profile_home=stamp)
        try:
            assert memo.lookup("exa", query, 2) is None
            assert extract_cache_get(page) is None
            memo.store("exa", query, 2, {"success": True, "owner": "other"})
            assert not extract_cache_put(page, "other")
        finally:
            reset_secret_scope(token)
    assert memo.lookup("exa", query, 2)["owner"] == "a"
    assert extract_cache_get(page)["content"] == "a"
    assert query not in repr(memo._store)
    assert "scope-fixture" not in repr(memo._store)


@pytest.fixture
def saved_web_keys(tmp_path, monkeypatch):
    """Use the actual profile reader and a scoped, synthetic vendor account."""
    from agent.secret_scope import reset_secret_scope, set_secret_scope

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    creds = {f"{name}_API_KEY": "fixture" for name in ("TAVILY", "PERPLEXITY", "EXA", "PARALLEL", "FIRECRAWL")}
    token = set_secret_scope(creds, profile_home=str(tmp_path))
    try:
        yield tmp_path / "config.yaml"
    finally:
        reset_secret_scope(token)


@pytest.mark.parametrize("web", [
    {"backend": "nous"}, {"search_backend": " NoUs "}, {"extract_backend": "nous"},
    {"use_gateway": True}, {"backend": "tavily", "use_gateway": "yes"},
    {"search_backend": "nous", "extract_backend": "nous", "backend": "perplexity"},
])
@pytest.mark.asyncio
async def test_retired_gateway_blocks_keys_and_fallbacks(saved_web_keys, web):
    import json
    from agent import web_search_registry as registry
    from hermes_cli.nous_subscription import _web_feature
    from tools import web_tools as wt

    saved_web_keys.write_text(json.dumps({"web": web}))
    with (
        patch("httpx.post") as post,
        patch("plugins.web.firecrawl.provider.Firecrawl") as sdk,
        patch("plugins.web.exa.provider._get_exa_client") as exa,
        patch("plugins.web.parallel.provider._client") as parallel,
        patch.object(wt, "_memoized_search") as memo,
        patch.object(wt, "_extract_safe_urls") as cache,
        patch.object(wt, "async_is_safe_url") as dns,
    ):
        assert wt._get_search_backend() == wt._get_extract_backend() == "nous"
        assert not wt.check_web_api_key() and not wt._web_search_ready() and not wt._web_extract_ready()
        assert wt._autodetect_backend() is None
        assert registry.get_active_search_provider() is registry.get_active_extract_provider() is None
        assert wt._managed_search_fallback(None, "transport failed", "query", 3) is None
        status = _web_feature(web, True, True)
        assert not status.available and not status.active and not status.managed_by_nous
        urls = ["https://example.invalid"]
        for result in (wt.web_search_tool("query"), await wt.web_extract_tool(urls)):
            assert "gateway is disabled" in json.loads(result)["error"]
        for provider in (PerplexityWebSearchProvider(), TavilyWebSearchProvider(), ExaWebSearchProvider(), ParallelWebSearchProvider()):
            assert not provider.is_available()
            assert "gateway is disabled" in provider.search("query")["error"]
        with pytest.raises(ValueError, match="gateway is disabled"):
            FirecrawlWebSearchProvider().search("query")
        assert "gateway is disabled" in TavilyWebSearchProvider().extract(urls)[0]["error"]
        for call in (post, sdk, exa, parallel, memo, cache, dns):
            call.assert_not_called()


@pytest.mark.parametrize("web,allowed", [
    ({"backend": "nous", "search_backend": "perplexity"}, "search"),
    ({"backend": "perplexity", "extract_backend": "nous"}, "search"),
    ({"use_gateway": True, "extract_backend": "tavily"}, "extract"),
    ({"backend": "tavily", "search_backend": "nous"}, "extract"),
])
@pytest.mark.asyncio
async def test_direct_pin_authorizes_only_the_selected_capability(saved_web_keys, web, allowed):
    import json
    import httpx
    from tools import web_tools as wt

    saved_web_keys.write_text(json.dumps({"web": web}))
    provider = PerplexityWebSearchProvider() if allowed == "search" else TavilyWebSearchProvider()
    urls = ["https://example.invalid"]
    reply = {"results": [{"url": urls[0], "title": "test", "raw_content": "fixture"}]}
    with (
        patch("httpx.post", return_value=httpx.Response(200, json=reply)) as post,
        patch("agent.web_search_registry.get_provider", side_effect={provider.name: provider}.get),
        patch.object(wt, "async_is_safe_url", return_value=True),
        patch("tools.web_result_cache.cache_enabled", return_value=False),
    ):
        assert wt.check_web_api_key() and provider.is_available()
        assert wt._web_search_ready() == (allowed == "search")
        assert wt._web_extract_ready() == (allowed == "extract")
        search = json.loads(wt.web_search_tool("query"))
        extract = json.loads(await wt.web_extract_tool(urls))
        if allowed == "search":
            assert search["success"] and "gateway is disabled" in extract["error"]
            assert "gateway is disabled" in provider.extract(urls)[0]["error"]
        else:
            assert "gateway is disabled" in search["error"] and "results" in extract
            assert "gateway is disabled" in provider.search("query")["error"]
        post.assert_called_once()
        assert post.call_args.args[0].endswith("/" + allowed)
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture"
