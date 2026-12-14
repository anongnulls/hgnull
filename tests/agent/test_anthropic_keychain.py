"""Direct API setup, resolution and failed refresh must leave external sign-ins alone."""

import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent import anthropic_credentials as credentials


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("fresh", [True, False])
def test_api_resolution_never_accesses_an_external_cli(monkeypatch, tmp_path, configured, fresh):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path / ".hgnull"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "ambient-test-value")
    monkeypatch.delenv("ANTHROPIC_TOKEN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "explicit-api-key" if configured else "")
    external = tmp_path / ".claude" / ".credentials.json"
    external.parent.mkdir()
    external.write_text('{"claudeAiOauth":{"expiresAt":%d}}' % (4102444800000 if fresh else 1))
    original = external.read_bytes()
    actual_open = Path.open

    def profile_only(path, *args, **kwargs):
        if path == external:
            pytest.fail("the API provider touched native account state")
        return actual_open(path, *args, **kwargs)

    def unexpected_subprocess(*args, **kwargs):
        pytest.fail("a credential lookup launched a process")

    pool = SimpleNamespace(_available_entries=Mock(return_value=([], [])), entry_id_for_api_key=Mock(return_value=None))
    with monkeypatch.context() as m:
        m.setattr("agent.credential_pool.load_pool", lambda *_: pool)
        m.setattr(Path, "open", profile_only)
        m.setattr(subprocess, "Popen", unexpected_subprocess)
        assert credentials.read_claude_code_credentials() is None
        assert credentials.resolve_anthropic_token() == ("explicit-api-key" if configured else None)
        assert credentials.refresh_anthropic_token_for_failed_key("unrecognized-test-key") is None
    assert external.read_bytes() == original


@pytest.mark.parametrize("source", ["claude_code", "hermes_pkce", "manual:hermes_pkce", "env:CLAUDE_CODE_OAUTH_TOKEN"])
def test_legacy_references_are_never_used_for_api_requests(monkeypatch, source):
    from agent.credential_pool import CredentialPool, PooledCredential

    entry = PooledCredential.from_dict("anthropic", {
        "source": source, "access_token": "fixture", "refresh_token": "fixture",
        "auth_type": "oauth", "expires_at_ms": 4102444800000,
    })
    pool = CredentialPool("anthropic", [entry])
    monkeypatch.setattr(credentials, "refresh_anthropic_oauth_pure", lambda *a, **k: pytest.fail("refresh attempted"))
    assert pool._available_entries(clear_expired=False, refresh=False) == ([], [])
    assert pool._refresh_entry(entry, force=True) is None
