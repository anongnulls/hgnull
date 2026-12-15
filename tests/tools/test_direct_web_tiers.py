"""Legacy free-only profiles must never silently use saved provider keys."""

from unittest.mock import patch

import pytest

from plugins.web.exa.provider import ExaWebSearchProvider
from plugins.web.firecrawl.provider import FirecrawlWebSearchProvider
from plugins.web.keenable.provider import KeenableWebSearchProvider
from plugins.web.parallel.provider import ParallelWebSearchProvider
from plugins.web.tavily.provider import TavilyWebSearchProvider


@pytest.mark.parametrize("provider", [
    ExaWebSearchProvider(), ParallelWebSearchProvider(), TavilyWebSearchProvider(),
    FirecrawlWebSearchProvider(), KeenableWebSearchProvider(),
])
@pytest.mark.asyncio
async def test_free_only_blocks_keyed_requests(provider, monkeypatch):
    import inspect

    from tools.web_tools import _is_backend_available, _autodetect_backend

    name = provider.name
    monkeypatch.setenv(f"{name.upper()}_API_KEY", "fixture")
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
        assert provider.get_setup_schema().get("web_tier") != "free"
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
