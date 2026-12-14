"""Consumer-account authorization is exclusively owned by the native CLI."""

from types import SimpleNamespace

import pytest


def test_direct_subscription_login_cannot_open_an_authorization_page(monkeypatch):
    from hermes_cli import auth_commands

    monkeypatch.setattr("webbrowser.open", lambda *a, **k: pytest.fail("unexpected browser"))
    assert "anthropic" not in auth_commands._OAUTH_DEFAULT_PROVIDERS
    assert "anthropic" not in auth_commands._OAUTH_ADD_SPECS
    with pytest.raises(SystemExit, match="Claude Code"):
        auth_commands._add_credential(SimpleNamespace(), "anthropic", None, "oauth")


def test_legacy_registration_is_never_used_for_token_exchange(monkeypatch):
    from agent import anthropic_credentials as credentials

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: pytest.fail("unexpected token exchange"))
    with pytest.raises(credentials.AnthropicOAuthError, match="Claude Code"):
        credentials.refresh_anthropic_oauth_pure("synthetic")
