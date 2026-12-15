"""Offline coverage for the bundled Google account and API-key routes."""

import json
import time
from types import SimpleNamespace

import httpx
import pytest

from hermes_cli.auth_constants import AuthError
from providers import get_provider_profile


@pytest.fixture
def ultra():
    return get_provider_profile("google-ai-ultra")


def test_profiles_are_available_without_plugin_installation(ultra):
    from hermes_cli.models_catalog_static import listed_canonical_providers
    from hermes_cli.provider_catalog import provider_catalog
    from terminal_backends.local_env_policy import _build_provider_env_blocklist

    for alias in ("google-account", "solstice", "solstice-oauth"):
        assert get_provider_profile(alias) is ultra
    assert get_provider_profile("google").name == "gemini"
    assert {"gemini", "google-ai-ultra"} <= {p.slug for p in listed_canonical_providers()}
    tabs = {p.slug: p.tab for p in provider_catalog()}
    assert tabs["gemini"] == "keys"
    assert tabs["google-ai-ultra"] == "accounts"
    assert ultra.account_card["cli_command"] == "hgnull auth add google-ai-ultra"
    assert {"HGNULL_GOOGLE_OAUTH_CLIENT_ID", "HGNULL_GOOGLE_OAUTH_CLIENT_SECRET"} <= set(
        _build_provider_env_blocklist()
    )


def test_unconfigured_login_stops_before_transport_or_browser(ultra, monkeypatch):
    from plugins.model_providers.google import account_auth

    for name in ultra.secret_env_vars:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "other-app")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "unrelated-fixture")
    monkeypatch.setattr(account_auth, "login", lambda *a, **k: pytest.fail("unexpected CLI login"))
    monkeypatch.setattr(account_auth, "start_pkce_session", lambda *a, **k: pytest.fail("unexpected sign-in"))
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **k: pytest.fail("unexpected HTTP"))
    assert not ultra.account_status()["logged_in"]
    for action in (ultra.start_pkce_login, lambda: ultra.auth_handler("add", SimpleNamespace())):
        with pytest.raises(AuthError, match="HGNULL_GOOGLE_OAUTH_CLIENT_ID"):
            action()


def test_account_store_is_profile_local_and_refuses_project_storage(tmp_path, ultra):
    from plugins.model_providers.google.account_store import GoogleAccountRecord, GoogleAccountStore, store_path_for_home
    from hermes_constants import get_hermes_home

    store = GoogleAccountStore()
    assert store.store_path == get_hermes_home().resolve() / "credentials" / "google_accounts.json"
    store.save_account(GoogleAccountRecord(sub="test-user"))
    assert store.file_mode() in (None, 0o600)
    assert store.dir_mode() in (None, 0o700)
    assert store.get_account().sub == "test-user"
    store.delete_account("test-user")
    assert not store.list_accounts()
    (tmp_path / "project" / ".git").mkdir(parents=True)
    with pytest.raises(ValueError):
        store_path_for_home(tmp_path / "project")


def test_direct_oauth_exchange_and_refresh_with_synthetic_responses(ultra, monkeypatch):
    from plugins.model_providers.google import account_auth, dpop

    # Keep every proof and simulated token in memory.
    class MemoryStore:
        record = None

        def get_account(self, sub=None):
            return self.record

        def save_account(self, record, **kwargs):
            self.record = record
            return record

        def resolve_effective_store(self):
            return self, False

        def update_tokens(self, sub, **tokens):
            from dataclasses import replace

            self.record = replace(self.record, **tokens)
            return self.record

    store = MemoryStore()
    calls = []

    def post(url, *, data, headers, timeout):
        assert url == dpop.GOOGLE_TOKEN_URL
        assert data["client_id"] == "approved-fixture"
        assert data["client_secret"] == "test-only"
        dpop.verify_dpop_proof(headers["DPoP"], expected_htm="POST", expected_htu=url)
        calls.append(data["grant_type"])
        if data["grant_type"] == "refresh_token":
            assert data["refresh_token"] == "first-refresh"
            return httpx.Response(200, json={"access_token": "second", "expires_in": 3600})
        claims = {
            "iss": "https://accounts.google.com",
            "aud": data["client_id"],
            "sub": "test-subject",
            "nonce": "test-nonce",
            "exp": int(time.time()) + 3600,
        }
        return httpx.Response(200, json={
            "scope": dpop.PER_USER_QUOTA_SCOPE,
            "access_token": "first",
            "refresh_token": "first-refresh",
            "id_token": "test." + dpop.b64url_encode(json.dumps(claims).encode()) + ".fixture",
        })

    monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
    monkeypatch.setenv("HGNULL_GOOGLE_OAUTH_CLIENT_ID", "approved-fixture")
    monkeypatch.setenv("HGNULL_GOOGLE_OAUTH_CLIENT_SECRET", "test-only")
    cfg = account_auth.google_oauth_config(store=store, http_post=post)
    assert cfg.authorize_url.startswith("https://accounts.google.com/")
    assert cfg.oidc_nonce and dpop.PER_USER_QUOTA_SCOPE in cfg.scopes
    tokens = cfg.token_request({
        "grant_type": "authorization_code", "code": "test-code", "code_verifier": "fixture",
        "redirect_uri": "http://127.0.0.1:1234/oauth2callback", "nonce": "test-nonce",
    })
    assert tokens["refresh_token"] == "google-account:test-subject"
    refreshed = account_auth.google_refresh_credential(store=store, http_post=post)(SimpleNamespace(
        access_token=tokens["access_token"], refresh_token=tokens["refresh_token"],
        extra={"google_sub": "test-subject"},
    ))
    assert refreshed["access_token"] == "second"
    assert calls == ["authorization_code", "refresh_token"]


def test_quota_route_uses_one_stateless_request_and_preserves_tool_calls(ultra):
    seen = []

    def respond(request):
        seen.append(str(request.url))
        assert request.headers["authorization"] == "Bearer fixture"
        assert not {"x-goog-api-key", "x-goog-user-project", "dpop", "x-goog-api-client"} & request.headers.keys()
        assert json.loads(request.content)["store"] is False
        return httpx.Response(200, json={
            "status": "completed",
            "steps": [{"type": "function_call", "name": "lookup", "arguments": {"item": 1}}],
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        client = ultra.create_client(
            api_key="fixture", http_client=http,
            default_headers={"x-goog-api-key": "other", "x-goog-user-project": "ambient"},
        )
        reply = client.chat.completions.create(
            model=ultra.fallback_models[0], messages=[{"role": "user", "content": "Look up item 1"}],
        )
    assert reply.choices[0].message.tool_calls[0].function.name == "lookup"
    assert seen == ["https://generativelanguage.googleapis.com/v1beta/interactions:createPerUserQuota"]
