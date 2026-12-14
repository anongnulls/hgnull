"""Read-only status, local metadata resolution and separate native-client ownership."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_generic_turn_uses_known_context_without_endpoint_discovery(monkeypatch):
    from agent import agent_init_ollama, model_metadata, usage_pricing

    monkeypatch.delenv("HGNULL_MODEL_METADATA_PROBES", raising=False)
    endpoint = "http://127.0.0.1:19451/v1"
    agent = SimpleNamespace(provider="custom", base_url=endpoint, api_key="", model="local-test", quiet_mode=True)
    for module, name in [
        (agent_init_ollama, "query_ollama_num_ctx"),
        (model_metadata, "detect_local_server_type"),
        (model_metadata, "probe_api_key"),
        (model_metadata, "_query_ollama_api_show_uncached"),
    ]:
        monkeypatch.setattr(module, name, lambda *a, **k: pytest.fail("unexpected model discovery"))
    agent_init_ollama._configure_ollama_num_ctx(agent, {}, None)
    assert agent._ollama_num_ctx is None
    assert model_metadata.get_model_context_length(agent.model, base_url=endpoint, provider=agent.provider) > 0
    assert model_metadata.get_model_context_length(
        agent.model, base_url=endpoint, provider=agent.provider, config_context_length=65536,
    ) == 65536
    assert model_metadata.fetch_endpoint_model_metadata(endpoint) == {}
    assert usage_pricing.get_pricing_entry(agent.model, agent.provider, endpoint) is None


def test_explicit_ollama_probe_or_override(monkeypatch):
    from agent import agent_init_ollama

    agent = SimpleNamespace(provider="custom", base_url="http://localhost:11434/v1",
                            api_key="", model="local-test", quiet_mode=True)
    probe = Mock(return_value=131072)
    monkeypatch.setattr(agent_init_ollama, "query_ollama_num_ctx", probe)
    monkeypatch.setenv("HGNULL_MODEL_METADATA_PROBES", "1")
    agent_init_ollama._configure_ollama_num_ctx(agent, {}, 65536)
    assert agent._ollama_num_ctx == 65536
    probe.assert_called_once()
    monkeypatch.delenv("HGNULL_MODEL_METADATA_PROBES")
    agent_init_ollama._configure_ollama_num_ctx(agent, {"ollama_num_ctx": 75000}, None)
    assert agent._ollama_num_ctx == 75000
    probe.assert_called_once()


def test_subscription_portal_needs_explicit_endpoints_and_client(monkeypatch):
    from hermes_cli import auth, auth_nous

    monkeypatch.setenv("NOUS_PORTAL_BASE_URL", "https://portal.example.test")
    monkeypatch.setenv("NOUS_INFERENCE_BASE_URL", "https://inference.example.test/v1")
    monkeypatch.delenv("HGNULL_PORTAL_CLIENT_ID", raising=False)
    monkeypatch.setattr(auth, "_request_device_code", lambda **k: pytest.fail("unexpected authorization"))
    assert not auth_nous.portal_configured()
    with pytest.raises(auth.AuthError, match="HGNULL_PORTAL_CLIENT_ID"):
        auth_nous._nous_device_code_login(open_browser=False)
    monkeypatch.setenv("HGNULL_PORTAL_CLIENT_ID", "operator-client")
    assert auth_nous.portal_configured()
    validate = auth_nous._validate_nous_inference_url_from_network
    assert validate("https://inference.example.test/v1") == "https://inference.example.test/v1"
    assert validate("https://inference.example.test:8443/v1") is None
    assert validate("https://other.example.test/v1") is None
    monkeypatch.setenv("NOUS_INFERENCE_BASE_URL", "http://inference.example.test/v1")
    assert not auth_nous.portal_configured()
    assert auth_nous.nous_install_scope() == "inference:invoke"
    assert auth_nous.nous_install_scope("inference:invoke cloud_agents:manage") == "inference:invoke cloud_agents:manage"
    assert auth_nous.nous_refresh_scope("inference:invoke") is None


def test_status_read_never_spends_refresh_grant(monkeypatch):
    from hermes_cli import auth

    monkeypatch.setattr(auth, "get_provider_auth_state", lambda provider: {"refresh_token": "fixture"})
    monkeypatch.setattr(auth, "resolve_nous_runtime_credentials", lambda: pytest.fail("unexpected token exchange"))
    auth.invalidate_nous_auth_status_cache()
    try:
        assert auth.get_nous_auth_status()["source"] == "auth_store_local"
    finally:
        auth.invalidate_nous_auth_status_cache()


def test_legacy_references_never_read_another_client_store(monkeypatch):
    from agent import anthropic_credentials
    from hermes_cli import auth, auth_codex

    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "external-fixture")
    monkeypatch.setenv("HGNULL_ADOPT_EXTERNAL_LOGINS", "1")
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in auth.PROVIDER_REGISTRY["anthropic"].api_key_env_vars
    assert anthropic_credentials.read_claude_code_credentials() is None
    assert anthropic_credentials.read_hermes_oauth_credentials() is None
    assert auth_codex._import_codex_cli_tokens() is None
    for source in ("claude_code", "hermes_pkce", "manual:hermes_pkce", "env:CLAUDE_CODE_OAUTH_TOKEN"):
        assert anthropic_credentials.is_external_subscription(SimpleNamespace(source=source, access_token="fixture"))


def test_native_cli_login_is_separate_from_api_access():
    from hermes_cli.auth_commands import _add_credential
    from agent.anthropic_adapter import build_anthropic_kwargs

    with pytest.raises(SystemExit, match="Claude Code"):
        _add_credential(SimpleNamespace(), "anthropic", None, "oauth")
    result = build_anthropic_kwargs(
        model="claude-sonnet-4-6", max_tokens=1024, is_oauth=True, reasoning_config=None,
        messages=[{"role": "system", "content": "Use session_search for this request."},
                  {"role": "user", "content": "hello"}],
        tools=[{"type": "function", "function": {"name": "session_search", "description": "Search",
                 "parameters": {"type": "object", "properties": {}}}}],
        tool_choice="session_search",
    )
    assert "Claude Code" not in str(result["system"])
    assert "session_search" in str(result["system"])
    assert result["tools"][0]["name"] == result["tool_choice"]["name"] == "session_search"


def test_external_and_desktop_secrets_are_not_exported():
    from terminal_backends.local import _sanitize_subprocess_env, hermes_subprocess_env

    private = {key: "synthetic" for key in (
        "CLAUDE_CODE_OAUTH_TOKEN", "HGNULL_GOOGLE_OAUTH_CLIENT_ID", "HGNULL_GOOGLE_OAUTH_CLIENT_SECRET")}
    for env in (_sanitize_subprocess_env(private), hermes_subprocess_env(base_env=private, inherit_credentials=True)):
        assert private.keys().isdisjoint(env)
