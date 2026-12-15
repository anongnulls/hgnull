"""Cross-component tests for process-scoped and durable credential identifiers."""

from types import SimpleNamespace
from unittest.mock import Mock, call


def test_cache_key_distinguishes_consumers_and_credential_suffixes(monkeypatch):
    from agent.fingerprints import cache_digest, persistent_digest
    from gateway.run_agent_cache import GatewayAgentCacheMixin

    signature = GatewayAgentCacheMixin._agent_config_signature
    first = signature("model", {"api_key": "test-key-first"}, [], "")
    assert first == signature("model", {"api_key": "test-key-first"}, [], "")
    assert first != signature("model", {"api_key": "test-key-second"}, [], "")
    assert cache_digest("gateway-token", "item") != cache_digest("google-cooldown", "item")
    stored = persistent_digest("fixture", purpose="example")
    monkeypatch.setattr("agent.fingerprints._PROCESS_KEY", bytes(32))
    assert first != signature("model", {"api_key": "test-key-first"}, [], "")
    assert stored == persistent_digest("fixture", purpose="example")


def test_sudo_mask_origin_is_local_and_changes_with_input(monkeypatch):
    from terminal_backends import sudo

    publish = Mock()
    monkeypatch.setattr(sudo, "publish_secret_source_values", publish)
    sudo._register_piped_sudo_password("synthetic-value")
    first = publish.call_args.kwargs["origin"]
    assert "synthetic" not in first
    sudo._register_piped_sudo_password("synthetic-value")
    assert first == publish.call_args.kwargs["origin"]
    sudo._register_piped_sudo_password("synthetic-different")
    assert first != publish.call_args.kwargs["origin"]
    monkeypatch.setattr(sudo, "_ORIGIN_KEY", bytes(32))
    sudo._register_piped_sudo_password("synthetic-value")
    assert first != publish.call_args.kwargs["origin"]


def test_reauth_all_keeps_public_server_names_separate(monkeypatch, capsys):
    from hermes_cli import mcp_config

    config = {
        "one": {"auth": "oauth", "url": "https://example.test", "client_secret": "fixture-one"},
        "unrelated": {"auth": "other", "url": "https://example.test"},
        "two": {"auth": "oauth", "url": "https://example.test", "client_secret": "fixture-two"},
    }
    reauth = Mock(return_value=True)
    monkeypatch.setattr(mcp_config, "_get_mcp_servers", lambda: config)
    monkeypatch.setattr(mcp_config, "_reauth_oauth_server", reauth)
    mcp_config.cmd_mcp_reauth(SimpleNamespace(all=True))
    assert reauth.call_args_list == [call("one", config["one"]), call("two", config["two"])]
    assert "fixture-" not in capsys.readouterr().out
