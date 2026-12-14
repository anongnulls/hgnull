"""Accounts Connected must follow Claude Code token validity, not token presence."""

from hermes_cli.web_server import _SESSION_TOKEN, app
from fastapi.testclient import TestClient

client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50321))
HEADERS = {"X-Hgnull-Session-Token": _SESSION_TOKEN}


def test_expired_claude_code_token_is_not_connected(monkeypatch):
    """A present but expired access token must not mark the account Connected."""
    from agent import anthropic_credentials

    monkeypatch.setattr(
        anthropic_credentials,
        "read_claude_code_credentials",
        lambda: {"accessToken": "stale-token", "expiresAt": 1},
    )

    resp = client.get("/api/providers/oauth", headers=HEADERS)
    assert resp.status_code == 200, resp.text
    providers = {p["id"]: p for p in resp.json()["providers"]}

    assert providers["claude-code"]["status"]["logged_in"] is False


def test_external_account_is_managed_only_by_its_provider(monkeypatch):
    from hermes_cli import auth as auth_mod

    def unexpected_clear(_provider):
        raise AssertionError("an external account must not reach the local credential store")

    monkeypatch.setattr(auth_mod, "clear_provider_auth", unexpected_clear)
    response = client.get("/api/providers/oauth", headers=HEADERS)
    assert response.status_code == 200
    card = next(p for p in response.json()["providers"] if p["id"] == "claude-code")
    assert card["disconnectable"] is False
    assert card["disconnect_command"] is None
    assert "Sign out in the provider's CLI" in card["disconnect_hint"]
    response = client.delete("/api/providers/oauth/claude-code", headers=HEADERS)
    assert response.status_code == 400
    assert "Sign out in the provider's CLI" in response.json()["detail"]


def test_disconnect_is_not_success_when_nothing_was_cleared(monkeypatch):
    """A no-op clear must not be a 200 the client can toast as removed."""
    from hermes_cli import auth as auth_mod

    monkeypatch.setattr(auth_mod, "clear_provider_auth", lambda _provider: False)

    resp = client.delete("/api/providers/oauth/openai-codex", headers=HEADERS)

    assert resp.status_code == 409, resp.text
    assert resp.json().get("ok") is not True


def test_disconnect_failure_does_not_echo_the_store_error(monkeypatch):
    from hermes_cli import auth as auth_mod

    secret = "auth store is read-only: /secret/hermes-home"

    def fail_clear(_provider):
        raise OSError(secret)

    monkeypatch.setattr(auth_mod, "clear_provider_auth", fail_clear)

    resp = client.delete("/api/providers/oauth/openai-codex", headers=HEADERS)

    assert resp.status_code == 500, resp.text
    assert secret not in resp.text

