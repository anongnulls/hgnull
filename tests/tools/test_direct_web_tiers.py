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
