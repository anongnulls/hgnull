"""Z.AI endpoint detection sends a GLM Coding Plan key to the Coding Plan endpoint (#42536)."""

from __future__ import annotations

import json

import pytest

from agent.fingerprints import persistent_digest


class _Resp:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


@pytest.fixture
def zai_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
    home = tmp_path / "hermes"
    home.mkdir()
    monkeypatch.setenv("HGNULL_HOME", str(home))
    for name in ("GLM_API_KEY", "ZAI_API_KEY", "Z_AI_API_KEY", "GLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    import hermes_cli.auth_zai_kimi as zai_kimi
    monkeypatch.setattr(zai_kimi, "_zai_probe_failed_until", {})
    # A key with Coding Plan quota and wallet balance: every endpoint answers 200.
    probed = []
    monkeypatch.setattr(zai_kimi.httpx, "post", lambda url, **_kw: probed.append(url) or _Resp(200))
    return home, probed


def test_coding_plan_endpoint_wins_when_every_endpoint_accepts_the_key(zai_home, monkeypatch):
    monkeypatch.setenv("GLM_API_KEY", "id.planandwallet")
    from hermes_cli.auth import resolve_api_key_provider_credentials

    assert resolve_api_key_provider_credentials("zai")["base_url"] == "https://api.z.ai/api/coding/paas/v4"


def test_finished_higher_priority_probe_wins_when_yielded_last(zai_home, monkeypatch):
    """A probe can be done before as_completed hands it back; priority, not yield order, decides."""
    import concurrent.futures as cf
    from hermes_cli.auth import detect_zai_endpoint

    def lowest_priority_first(futures):
        cf.wait(futures)
        return reversed(list(futures))

    monkeypatch.setattr(cf, "as_completed", lowest_priority_first)
    assert detect_zai_endpoint("id.planandwallet", timeout=1.0)["id"] == "coding-global"


@pytest.mark.parametrize(("cached_id", "cached_url", "status", "expected"), [
    ("global", "https://api.z.ai/api/paas/v4", 200, "https://api.z.ai/api/coding/paas/v4"),
    # A China-only key whose refresh fails keeps its cached URL, not the Global registry default.
    ("cn", "https://open.bigmodel.cn/api/paas/v4", 401, "https://open.bigmodel.cn/api/paas/v4"),
    ("coding-global", "https://api.z.ai/api/coding/paas/v4", 200, "https://api.z.ai/api/coding/paas/v4"),
])
def test_generic_pick_cached_by_the_old_order_is_probed_again(zai_home, monkeypatch, cached_id, cached_url, status, expected):
    home, _probed = zai_home
    from hermes_cli import auth
    import hermes_cli.auth_zai_kimi as zai_kimi
    monkeypatch.setattr(zai_kimi.httpx, "post", lambda url, **_kw: _Resp(status))
    # Count detections, not HTTP calls: a won detection leaves its slower probes running.
    detections = []
    detect = auth.detect_zai_endpoint
    monkeypatch.setattr(auth, "detect_zai_endpoint", lambda *a, **kw: detections.append(1) or detect(*a, **kw))
    key = "id.planandwallet"
    cached = {"base_url": cached_url, "endpoint_id": cached_id, "key_hash": persistent_digest(key, purpose="zai-endpoint")}
    store = {"version": 1, "providers": {"zai": {"detected_endpoint": cached}}}
    (home / "auth.json").write_text(json.dumps(store), encoding="utf-8")
    monkeypatch.setenv("GLM_API_KEY", key)

    assert auth.resolve_api_key_provider_credentials("zai")["base_url"] == expected
    assert auth.resolve_api_key_provider_credentials("zai")["base_url"] == expected
    assert len(detections) == (0 if cached_id.startswith("coding-") else 1)


# An ordinary throttle whose request id happens to contain Z.AI's 1113 billing code is still a throttle.
_THROTTLE_1113_IN_REQUEST_ID = {"error": {"code": "1302", "message": "Rate limit reached"}, "request_id": "2026120111134200"}


@pytest.mark.parametrize(("outage_status", "outage_body"), [(503, None), (429, _THROTTLE_1113_IN_REQUEST_ID)])
def test_generic_pick_after_a_coding_plan_outage_is_probed_again(zai_home, monkeypatch, outage_status, outage_body):
    """A throttled/down Coding Plan probe is no verdict: the wallet-billed winner is not kept for good."""
    import time as _time
    import hermes_cli.auth_zai_kimi as zai_kimi
    from hermes_cli.auth import resolve_api_key_provider_credentials

    coding_up = []
    monkeypatch.setattr(zai_kimi.httpx, "post",
                        lambda url, **_kw: _Resp(200) if coding_up or "/coding/" not in url else _Resp(outage_status, outage_body))
    monkeypatch.setenv("GLM_API_KEY", "id.planandwallet")
    assert resolve_api_key_provider_credentials("zai")["base_url"] == "https://api.z.ai/api/paas/v4"

    coding_up.append(1)
    later = _time.time() + zai_kimi._ZAI_PROBE_FAILURE_TTL_SECONDS + 1
    monkeypatch.setattr(zai_kimi.time, "time", lambda: later)
    assert resolve_api_key_provider_credentials("zai")["base_url"] == "https://api.z.ai/api/coding/paas/v4"


def _write_old_endpoint(home, *, url="https://api.z.ai/api/coding/paas/v4"):
    # Legacy 16-character SHA-256 prefix of the fixture string "synthetic-plan".
    cached = {"base_url": url, "endpoint_id": "coding-global", "key_hash": "42fa695eb607508e"}
    store = {"version": 1, "providers": {"zai": {"detected_endpoint": cached}}}
    path = home / "auth.json"
    path.write_text(json.dumps(store), encoding="utf-8")
    return path, cached


def test_old_plan_endpoint_requires_fresh_proof_and_is_rebound(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai

    home, probed = zai_home
    path, cached = _write_old_endpoint(home)
    monkeypatch.setattr(zai, "_zai_unpersisted_endpoints", {})
    for _ in range(2):
        assert zai.detect_cached_zai_base_url("synthetic-plan", zai.ZAI_ENDPOINTS[2][1]) == cached["base_url"]
    assert probed == [cached["base_url"] + "/chat/completions"]
    migrated = json.loads(path.read_text())["providers"]["zai"]["detected_endpoint"]
    assert migrated["key_hash"] == persistent_digest("synthetic-plan", purpose="zai-endpoint")
    assert migrated["endpoint_id"] == cached["endpoint_id"] and migrated["base_url"] == cached["base_url"]


@pytest.mark.parametrize("status", [401, 503])
def test_old_plan_outage_never_charges_wallet_or_overwrites_binding(zai_home, monkeypatch, status):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.auth_constants import AuthError

    home, probed = zai_home
    path, cached = _write_old_endpoint(home)
    before = path.read_bytes()
    monkeypatch.setattr(zai, "_zai_unpersisted_endpoints", {})
    monkeypatch.setattr(zai.httpx, "post", lambda url, **kw: probed.append(url) or _Resp(status))
    for _ in range(2):
        with pytest.raises(AuthError, match="GLM_BASE_URL") as exc:
            zai.detect_cached_zai_base_url("synthetic-plan", zai.ZAI_ENDPOINTS[2][1])
        assert exc.value.retryable == (status == 503)
    assert set(probed) == {cached["base_url"] + "/chat/completions"}
    assert path.read_bytes() == before


def test_unknown_legacy_endpoint_is_never_contacted(zai_home):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.auth_constants import AuthError

    home, probed = zai_home
    _write_old_endpoint(home, url="https://other.invalid/example")
    with pytest.raises(AuthError, match="GLM_BASE_URL"):
        zai.detect_cached_zai_base_url("synthetic-plan", zai.ZAI_ENDPOINTS[2][1])
    assert not probed
