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


def test_sudo_mask_origin_is_local_and_changes_with_input(monkeypatch, tmp_path):
    from agent.fingerprints import cache_digest
    from terminal_backends import sudo

    home = Mock(return_value=tmp_path / "first")
    monkeypatch.setattr(sudo, "get_hermes_home", home)
    stretch = Mock(side_effect=AssertionError("password stretching on the command path"))
    monkeypatch.setattr("hashlib.pbkdf2_hmac", stretch)
    publish = Mock()
    monkeypatch.setattr(sudo, "publish_secret_source_values", publish)
    sudo._register_piped_sudo_password("synthetic-value")
    first = publish.call_args.kwargs["origin"]
    assert "synthetic" not in first
    assert first == "sudo-password:" + cache_digest("sudo-mask-origin", "synthetic-value").hex()[:32]
    home.return_value = tmp_path / "second"
    sudo._register_piped_sudo_password("synthetic-value")
    assert first == publish.call_args.kwargs["origin"]
    assert publish.call_args_list == [
        call(tmp_path / home_name, {"SUDO_PASSWORD": "synthetic-value"},
             origin=first, min_chars=sudo.MIN_KNOWN_SECRET_CHARS)
        for home_name in ("first", "second")
    ]
    sudo._register_piped_sudo_password("synthetic-different")
    assert first != publish.call_args.kwargs["origin"]
    monkeypatch.setattr("agent.fingerprints._PROCESS_KEY", bytes(32))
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


def test_reauth_uses_printable_names_even_when_display_redacts_them(monkeypatch, capsys):
    from hermes_cli import mcp_config

    config = {"auth": "oauth", "url": "https://example.test"}
    reauth = Mock(return_value=True)
    label = "sk-production"
    monkeypatch.setattr(mcp_config, "_get_mcp_servers", lambda: {
        label: config, "bad\nname": config, None: config, "  ": config,
    })
    monkeypatch.setattr(mcp_config, "_reauth_oauth_server", reauth)
    for all_servers in (True, False):
        mcp_config.cmd_mcp_reauth(SimpleNamespace(all=all_servers, name=label, flow="device"))
        reauth.assert_called_once_with(label, config, flow="device")
        assert label not in capsys.readouterr().out
        reauth.reset_mock()


def test_expanded_unicode_names_reuse_pre_upgrade_profile_directories(tmp_path):
    import hashlib
    from agent.isolation import resolve_mcp_home, resolve_provider_home

    name = "\u0130" * 40
    suffix = hashlib.sha256(name.lower().encode()).hexdigest()[:8]
    previous = ("i-" * 28)[:55] + "-" + suffix
    for category, resolve in (("mcp", resolve_mcp_home), ("providers", resolve_provider_home)):
        root = tmp_path / category / previous
        root.mkdir(parents=True)
        assert resolve(name, hermes_home=tmp_path, create=False).root == root


def test_borrowed_grant_migrates_without_clearing_restrictions():
    from agent.credential_pool import PooledCredential, STATUS_DEAD, _upsert_entry
    from agent.credential_persistence import matches_secret_fingerprint

    source = "env:OPENROUTER_API_KEY"
    rows = [PooledCredential.from_dict("openrouter", {
        "source": source, "secret_fingerprint": "sha256:" + "0" * 16,
        "last_status": STATUS_DEAD, "model_cooldowns": {"restricted": 123.0},
    })]
    assert _upsert_entry(rows, "openrouter", source, {"access_token": "fixture-grant"})
    migrated = rows[0].to_dict()
    assert migrated["last_status"] == STATUS_DEAD
    assert migrated["model_cooldowns"] == {"restricted": 123.0}
    assert matches_secret_fingerprint("fixture-grant", migrated["secret_fingerprint"])
    assert "fixture-grant" not in repr(migrated)
    rows = [PooledCredential.from_dict("openrouter", migrated)]
    assert _upsert_entry(rows, "openrouter", source, {"access_token": "replacement-grant"})
    assert rows[0].last_status is None and not rows[0].model_cooldowns


def test_legacy_config_recovery_explains_how_to_reauthorize(tmp_path, monkeypatch):
    import json
    import pytest
    from gateway import run, session_persistence, session_policy_credentials as credentials

    key = ["model", "api_key"]
    old = "sha256:" + "0" * 16
    ref = credentials.PREFIX + json.dumps({"entries": [[key, old]]})
    policy = SimpleNamespace(config_secret_ref=ref, follows_profile=False)
    state = SimpleNamespace(scope=SimpleNamespace(profile_dir=tmp_path))
    monkeypatch.setattr(session_persistence, "authority_persistence", lambda _: state)
    monkeypatch.setattr(credentials, "_check_scope", lambda *args: None)
    monkeypatch.setattr(credentials, "_route_paths", lambda _: {tuple(key)})
    monkeypatch.setattr(run, "_load_gateway_config", lambda _: {"model": {"api_key": "test-key"}})
    with pytest.raises(credentials.AuthorityRefusal) as refusal:
        credentials.recover_config_secrets(SimpleNamespace(), policy)
    assert refusal.value.reason == "launch_credentials_unavailable"
    assert "/new" in refusal.value.detail
    assert "test-key" not in refusal.value.detail
