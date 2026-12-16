"""Profile-only rotation failures must survive restarts without permitting a replay."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent import anthropic_credentials as AA
from agent.auxiliary_client import _refresh_provider_credentials
from agent.credential_pool import AUTH_TYPE_OAUTH, CredentialPool, PooledCredential, _RefreshDone
from agent.credential_persistence import fingerprint_secret_value

_STALE_ACCESS = "test-stale-access"
_STALE_REFRESH = "test-stale-refresh"
_ROTATED_ACCESS = "test-rotated-access"
_ROTATED_REFRESH = "test-rotated-refresh"
_INDEPENDENT_ACCESS = "test-independent-access"
_INDEPENDENT_REFRESH = "test-independent-refresh"


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.delenv("HGNULL_ALLOW_AMBIENT_AUTH", raising=False)
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    AA._SPENT_ROTATION_FINGERPRINTS.clear()
    yield tmp_path
    AA._SPENT_ROTATION_FINGERPRINTS.clear()


def _seed_pool(home, *pairs):
    rows = [
        {
            "id": f"manual-{i}", "auth_type": AUTH_TYPE_OAUTH, "priority": i,
            "source": "manual", "access_token": access, "refresh_token": refresh,
            "expires_at_ms": int(time.time() * 1000) + 3_600_000,
        }
        for i, (access, refresh) in enumerate(pairs)
    ]
    store = {"version": 1, "credential_pool": {"anthropic": rows}}
    (home / "auth.json").write_text(json.dumps(store), encoding="utf-8")


def _rotate(monkeypatch, *, fail):
    """Exercise the profile singleton writer without invoking external subscription discovery."""
    entry = PooledCredential(
        provider="anthropic", id="test", label="test", auth_type=AUTH_TYPE_OAUTH,
        priority=0, source="hermes_pkce", access_token=_STALE_ACCESS, refresh_token=_STALE_REFRESH,
    )
    pool = CredentialPool("anthropic", [entry])
    post = Mock(return_value={
        "access_token": _ROTATED_ACCESS, "refresh_token": _ROTATED_REFRESH,
        "expires_at_ms": int(time.time() * 1000) + 3_600_000,
    })
    monkeypatch.setattr(AA, "refresh_anthropic_oauth_pure", post)
    path = AA.spent_rotation_source_path(entry.source)
    if fail:
        original = AA._atomic_write_private_json

        def write(target, payload):
            if target == path:
                raise PermissionError("test write failure")
            original(target, payload)

        monkeypatch.setattr(AA, "_atomic_write_private_json", write)
        with pytest.raises(_RefreshDone):
            pool._refresh_anthropic(entry)
        assert not path.exists()
    else:
        updated = pool._refresh_anthropic(entry)
        assert updated.access_token == _ROTATED_ACCESS
        assert json.loads(path.read_text(encoding="utf-8"))["refreshToken"] == _ROTATED_REFRESH
    post.assert_called_once_with(_STALE_REFRESH, use_json=True)
    return path, post


def test_registry_matches_only_the_recorded_secret():
    AA.mark_rotation_consumed_uncommitted(_STALE_REFRESH, "", None)
    assert AA.is_rotation_consumed_uncommitted(_STALE_REFRESH)
    assert not AA.is_rotation_consumed_uncommitted(_INDEPENDENT_REFRESH)
    assert not AA.is_rotation_consumed_uncommitted("")
    assert not AA.is_rotation_consumed_uncommitted(None)


def test_registry_stays_bounded():
    for i in range(AA._SPENT_ROTATION_MAX_TRACKED * 2):
        AA.mark_rotation_consumed_uncommitted(f"test-refresh-{i}")
    assert len(AA._SPENT_ROTATION_FINGERPRINTS) == AA._SPENT_ROTATION_MAX_TRACKED
    assert AA.is_rotation_consumed_uncommitted(f"test-refresh-{AA._SPENT_ROTATION_MAX_TRACKED * 2 - 1}")
    assert not AA.is_rotation_consumed_uncommitted("test-refresh-0")


def test_resolve_returns_none_when_the_rotation_could_not_commit(profile, monkeypatch):
    _rotate(monkeypatch, fail=True)
    _seed_pool(profile, (_STALE_ACCESS, _STALE_REFRESH))
    assert AA.resolve_anthropic_token() is None


def test_auxiliary_refresh_reports_failure_for_a_lost_commit(profile, monkeypatch):
    _, post = _rotate(monkeypatch, fail=True)
    _seed_pool(profile, (_STALE_ACCESS, _STALE_REFRESH))
    assert not _refresh_provider_credentials("anthropic", failed_api_key=_STALE_ACCESS)
    assert post.call_count == 1


def test_independent_pool_credential_stays_eligible(profile, monkeypatch):
    _rotate(monkeypatch, fail=True)
    _seed_pool(profile, (_STALE_ACCESS, _STALE_REFRESH), (_INDEPENDENT_ACCESS, _INDEPENDENT_REFRESH))
    assert AA.resolve_anthropic_token() == _INDEPENDENT_ACCESS


def test_successful_commit_leaves_the_credential_usable(profile, monkeypatch):
    _rotate(monkeypatch, fail=False)
    _seed_pool(profile, (_ROTATED_ACCESS, _ROTATED_REFRESH))
    assert AA.resolve_anthropic_token() == _ROTATED_ACCESS
    assert AA._SPENT_ROTATION_FINGERPRINTS == {}


def test_failed_commit_persists_the_verdict_to_the_sidecar(monkeypatch):
    path, _ = _rotate(monkeypatch, fail=True)
    raw = AA._spent_rotation_sidecar_path(path).read_text(encoding="utf-8")
    fingerprints = set(json.loads(raw)["fingerprints"])
    assert fingerprint_secret_value(_STALE_REFRESH) in fingerprints
    assert fingerprint_secret_value(_STALE_ACCESS) in fingerprints
    for secret in (_STALE_ACCESS, _STALE_REFRESH, _ROTATED_ACCESS, _ROTATED_REFRESH):
        assert secret not in raw


_SECOND_PROCESS_WITNESS = r"""
import json
from unittest.mock import Mock

import agent.anthropic_credentials as AA
from agent.credential_pool import CredentialPool, PooledCredential, _RefreshDone

entry = PooledCredential(
    provider="anthropic", id="test", label="test", auth_type="oauth", priority=0,
    source="hermes_pkce", access_token="test-stale-access", refresh_token="test-stale-refresh",
)
source = AA.spent_rotation_source_path(entry.source)
pool = CredentialPool("anthropic", [entry])
post = AA.refresh_anthropic_oauth_pure = Mock(side_effect=AssertionError("replayed spent refresh"))
result = {
    "registry_empty": not AA._SPENT_ROTATION_FINGERPRINTS,
    "blocked_access": AA.is_rotation_consumed_uncommitted(entry.access_token, source_path=source),
    "blocked_refresh": AA.is_rotation_consumed_uncommitted(entry.refresh_token, source_path=source),
}
try:
    pool._refresh_anthropic(entry)
except _RefreshDone:
    result["blocked_without_post"] = not post.called
print(json.dumps(result))
"""


@pytest.mark.parametrize("legacy", [False, True])
def test_second_process_adopts_the_terminal_verdict(profile, monkeypatch, legacy):
    path, _ = _rotate(monkeypatch, fail=True)
    sidecar = AA._spent_rotation_sidecar_path(path)
    assert sidecar.exists()
    if legacy:
        old = ["sha256:" + hashlib.sha256(s.encode()).hexdigest()[:16] for s in (_STALE_ACCESS, _STALE_REFRESH)]
        sidecar.write_text(json.dumps({"fingerprints": old}), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _SECOND_PROCESS_WITNESS],
        capture_output=True, text=True, timeout=60, check=True, stdin=subprocess.DEVNULL,
        env={
            "HGNULL_HOME": str(profile), "HOME": str(profile), "HGNULL_STRICT_EGRESS": "1",
            "PYTHONPATH": str(Path(__file__).resolve().parents[2]), "PATH": os.environ.get("PATH", ""),
        },
    )
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == {
        "registry_empty": True, "blocked_access": True, "blocked_refresh": True, "blocked_without_post": True,
    }


def test_control_without_sidecar_still_resolves(profile):
    _seed_pool(profile, (_STALE_ACCESS, _STALE_REFRESH))
    assert not AA._spent_rotation_sidecar_path(AA.spent_rotation_source_path("hermes_pkce")).exists()
    assert AA.resolve_anthropic_token() == _STALE_ACCESS


def test_legacy_quarantine_is_local_to_the_affected_source(profile):
    source = AA.spent_rotation_source_path("hermes_pkce")
    old = "sha256:" + "a" * 16
    AA._append_spent_rotation_sidecar(source, [old])
    # Even a different value cannot establish a trusted rotation of this source.
    assert AA.is_rotation_consumed_uncommitted(_ROTATED_ACCESS, source_path=source)
    AA._append_spent_rotation_sidecar(source, ["sha256:pbkdf2-v1:" + f"{i:064x}" for i in range(300)])
    assert old in AA._read_spent_rotation_sidecar(source)
    assert not AA.is_rotation_consumed_uncommitted(_INDEPENDENT_ACCESS, source_path=profile / "other")
    _seed_pool(profile, (_INDEPENDENT_ACCESS, _INDEPENDENT_REFRESH))
    assert AA.resolve_anthropic_token() == _INDEPENDENT_ACCESS
