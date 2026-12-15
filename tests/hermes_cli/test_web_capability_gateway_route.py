"""Retired managed web pins block saved keys until a direct capability is selected."""

import types

import pytest


@pytest.fixture()
def client(monkeypatch, _isolate_hermes_home):
    starlette = pytest.importorskip("starlette.testclient")
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    test_client = starlette.TestClient(app)
    test_client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return test_client


def test_web_capability_picks_require_explicit_direct_choice(client, monkeypatch):
    import plugins.web.firecrawl.provider as fc
    import tools.web_tools as wt
    from hermes_cli.config import load_config, save_config

    config = load_config()
    config["web"] = {"backend": "firecrawl", "use_gateway": True}
    save_config(config)
    monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-own-key")
    monkeypatch.setattr(fc, "Firecrawl", lambda **kw: types.SimpleNamespace(kwargs=kw), raising=False)
    monkeypatch.setattr(wt, "_firecrawl_client", None, raising=False)

    def put(**body):
        assert client.put("/api/tools/toolsets/web/provider", json=body).status_code == 200
        return client.get("/api/tools/toolsets/web/config").json()

    original = client.get("/api/tools/toolsets/web/config").json()
    assert original["active_search_backend"] is original["active_extract_backend"] is None
    assert all(row["name"] != "Nous Subscription" for row in original["providers"])
    for extra in ({}, {"capability": "extract"}):
        refused = client.put("/api/tools/toolsets/web/provider", json={"provider": "Nous Subscription", **extra})
        assert refused.status_code == 400
        assert load_config()["web"]["use_gateway"]

    data = put(provider="Firecrawl", capability="search")
    assert (data["search_via_nous"], data["extract_via_nous"]) == (False, False)
    assert data["active_search_backend"] == "firecrawl" and data["active_extract_backend"] is None
    assert fc._get_firecrawl_client("search").kwargs["api_key"] == "fc-own-key"
    with pytest.raises(ValueError, match="gateway is disabled"):
        fc._get_firecrawl_client("extract")

    data = put(provider="Firecrawl", capability="extract")
    assert data["active_search_backend"] == data["active_extract_backend"] == "firecrawl"
    assert fc._get_firecrawl_client("extract").kwargs["api_key"] == "fc-own-key"


@pytest.mark.parametrize("web,search,extract", [
    ({"use_gateway": True, "search_backend": "perplexity"}, "perplexity", None),
    ({"backend": "nous", "extract_backend": "perplexity"}, None, "perplexity"),
    ({"backend": "perplexity"}, "perplexity", "perplexity"),
    ({"backend": "perplexity", "provider_tier": {"perplexity": "auto"}}, "perplexity", "perplexity"),
    ({"backend": "perplexity", "provider_tier": {"perplexity": "paid"}}, "perplexity", "perplexity"),
    ({"backend": "perplexity", "provider_tier": {"perplexity": "free"}}, None, None),
    ({"backend": "tavily", "provider_tier": {"tavily": "free"}}, None, None),
    ({"backend": "keenable"}, None, None),
    ({"backend": "parallel"}, None, None),
    ({"backend": "brave-free"}, "brave-free", None),
    ({"search_backend": "perplexity", "extract_backend": "tavily"}, "perplexity", "tavily"),
    ({"search_backend": "perplexity", "extract_backend": "tavily",
      "provider_tier": {"perplexity": "free"}}, None, "tavily"),
])
def test_picker_and_tools_use_only_ready_capabilities(client, monkeypatch, tmp_path, web, search, extract):
    import json
    from hermes_cli.tools_config import _toolset_has_keys
    from tools import web_tools as wt

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.delenv("HGNULL_ALLOW_AMBIENT_AUTH", raising=False)
    (tmp_path / "config.yaml").write_text(json.dumps({"web": web}))
    (tmp_path / ".env").write_text(
        "PERPLEXITY_API_KEY=fixture\nTAVILY_API_KEY=fixture\nBRAVE_SEARCH_API_KEY=fixture\n"
    )
    data = client.get("/api/tools/toolsets/web/config").json()
    assert data["active_search_backend"] == search
    assert data["active_extract_backend"] == extract
    assert data["configured_search_backend"] == wt._get_search_backend()
    assert data["configured_extract_backend"] == wt._get_extract_backend()
    selected = [row for row in data["providers"] if row["is_active"]]
    assert {row["web_backend"] for row in selected} == {search, extract} - {None}
    assert data["active_provider"] == (selected[0]["name"] if selected else None)
    assert all(row["status"] == "ready" for row in selected)
    assert wt._web_search_ready() == bool(search)
    assert wt._web_extract_ready() == bool(extract)
    assert wt.check_web_api_key() == _toolset_has_keys("web") == bool(search or extract)
