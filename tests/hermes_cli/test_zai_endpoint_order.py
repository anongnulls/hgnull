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


def _write_old_endpoint(home, *, endpoint_id="coding-global", url="https://api.z.ai/api/coding/paas/v4"):
    # Legacy 16-character SHA-256 prefix of the fixture string "synthetic-plan".
    cached = {"base_url": url, "endpoint_id": endpoint_id, "key_hash": "42fa695eb607508e"}
    store = {"version": 1, "providers": {"zai": {"detected_endpoint": cached}}}
    path = home / "auth.json"
    path.write_text(json.dumps(store), encoding="utf-8")
    return path, cached


def test_old_plan_endpoint_requires_fresh_proof_and_is_rebound(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai

    home, probed = zai_home
    path, cached = _write_old_endpoint(home)
    monkeypatch.setattr(zai, "_zai_unpersisted_endpoints", {})
    with pytest.raises(zai.AuthError, match="GLM_BASE_URL"):
        zai.detect_cached_zai_base_url("synthetic-plan", zai.ZAI_ENDPOINTS[2][1])
    assert not probed
    zai.confirm_zai_endpoint("synthetic-plan", cached["base_url"])
    for _ in range(2):
        assert zai.detect_cached_zai_base_url("synthetic-plan", zai.ZAI_ENDPOINTS[2][1]) == cached["base_url"]
    assert probed == [cached["base_url"] + "/chat/completions"]
    migrated = json.loads(path.read_text())["providers"]["zai"]["detected_endpoint"]
    assert migrated["probe_order"] == "operator-confirmed"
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
            zai.confirm_zai_endpoint("synthetic-plan", cached["base_url"])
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


def test_legacy_generic_record_cannot_bind_another_key(zai_home, monkeypatch):
    from hermes_cli import auth, auth_zai_kimi as zai

    home, probed = zai_home
    path, _ = _write_old_endpoint(home, endpoint_id="global", url=zai.ZAI_ENDPOINTS[2][1])
    before = path.read_bytes()
    monkeypatch.setenv("GLM_API_KEY", "synthetic-rotated")
    with pytest.raises(zai.AuthError, match="hgnull model") as exc:
        auth.resolve_api_key_provider_credentials("zai")
    assert exc.value.code == "endpoint_confirmation_required"
    monkeypatch.setenv("GLM_BASE_URL", zai.ZAI_ENDPOINTS[0][1])
    assert auth.resolve_api_key_provider_credentials("zai")["base_url"] == zai.ZAI_ENDPOINTS[0][1]
    assert not probed
    assert path.read_bytes() == before


@pytest.mark.parametrize("selection", [None, 0, -1, 1, 3])
def test_explicit_zai_picker_rebinds_only_after_positive_selection(zai_home, monkeypatch, selection):
    from hermes_cli import auth_zai_kimi as zai, model_setup_flows as flows

    home, probed = zai_home
    path, _ = _write_old_endpoint(home, endpoint_id="global", url=zai.ZAI_ENDPOINTS[2][1])
    before = path.read_bytes()
    catalogs = []

    def choose(choices, *, default, title):
        assert default == 0 and choices[default].startswith("Cancel")
        assert "Coding Plan" in choices[1]
        return selection

    monkeypatch.setattr(flows, "_ensure_flow_api_key", lambda *a: ("old", "synthetic-rotated", False))
    monkeypatch.setattr(flows, "_env_base_url", lambda _: "")
    monkeypatch.setattr("hermes_cli.config.load_config", dict)
    monkeypatch.setattr("hermes_cli.config.save_env_value", lambda *a: pytest.fail("unbound override"))
    monkeypatch.setattr("hermes_cli.main_provider_setup._prompt_provider_choice", choose)
    monkeypatch.setattr(flows, "_api_key_provider_model_list", lambda *a: catalogs.append(a[-1]) or [])
    monkeypatch.setattr(flows, "_pick_model_or_prompt", lambda *a, **kw: None)
    monkeypatch.setattr(flows, "_finish_model", lambda *a, **kw: None)
    flows._model_flow_api_key_provider({}, "zai")

    if selection in (None, 0, -1):
        assert not probed and not catalogs
        assert path.read_bytes() == before
    else:
        expected = zai.ZAI_ENDPOINTS[selection - 1][1]
        assert catalogs == [expected]
        assert zai.detect_cached_zai_base_url("synthetic-rotated", "") == expected
        assert probed == [expected + "/chat/completions"]
        migrated = json.loads(path.read_text())["providers"]["zai"]["detected_endpoint"]
        assert migrated["key_hash"] == persistent_digest("synthetic-rotated", purpose="zai-endpoint")


def test_failed_confirmation_write_keeps_old_binding(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai

    home, probed = zai_home
    path, cached = _write_old_endpoint(home)
    before = path.read_bytes()

    def fail(_store):
        raise OSError("private failure")

    monkeypatch.setattr("hermes_cli.auth._save_auth_store", fail)
    with pytest.raises(zai.AuthError, match="GLM_BASE_URL") as exc:
        zai.confirm_zai_endpoint("synthetic-plan", cached["base_url"])
    assert "private failure" not in str(exc.value)
    assert exc.value.code == "endpoint_save_failed"
    assert probed == [cached["base_url"] + "/chat/completions"]
    assert path.read_bytes() == before


def test_confirmation_preserves_concurrent_binding_change(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai

    home, _ = zai_home
    path, cached = _write_old_endpoint(home)
    newer = dict(cached, key_hash=persistent_digest("other-plan", purpose="zai-endpoint"))
    updated = json.dumps({"version": 1, "providers": {"zai": {"detected_endpoint": newer}}})

    def race(*args, **kwargs):
        path.write_text(updated, encoding="utf-8")
        return _Resp(200)

    monkeypatch.setattr(zai.httpx, "post", race)
    with pytest.raises(zai.AuthError) as exc:
        zai.confirm_zai_endpoint("synthetic-plan", cached["base_url"])
    assert exc.value.code == "endpoint_changed"
    assert path.read_text(encoding="utf-8") == updated


def test_explicit_zai_key_requires_confirmation_then_uses_its_own_binding(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.runtime_provider import resolve_runtime_provider

    home, probed = zai_home
    coding, generic = zai.ZAI_ENDPOINTS[0][1], zai.ZAI_ENDPOINTS[2][1]
    path, _ = _write_old_endpoint(home, endpoint_id="global", url=generic)
    before = path.read_bytes()
    monkeypatch.setenv("GLM_API_KEY", "synthetic-other")
    monkeypatch.setattr("hermes_cli.runtime_provider._get_model_config",
                        lambda: {"provider": "zai", "base_url": generic, "default": "glm-5"})
    explicit = "synthetic-rotated"

    with pytest.raises(zai.AuthError) as exc:
        resolve_runtime_provider(requested="zai", explicit_api_key=explicit)
    assert exc.value.code == "endpoint_confirmation_required"
    assert not probed and path.read_bytes() == before

    zai.confirm_zai_endpoint(explicit, coding)
    runtime = resolve_runtime_provider(requested="zai", explicit_api_key=explicit)
    assert runtime["base_url"] == coding and runtime["api_key"] == explicit
    assert probed == [coding + "/chat/completions"]


def test_explicit_zai_url_and_provider_env_bypass_unverified_binding(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.runtime_provider import resolve_runtime_provider

    home, probed = zai_home
    coding, other = zai.ZAI_ENDPOINTS[0][1], zai.ZAI_ENDPOINTS[1][1]
    path, _ = _write_old_endpoint(home)
    before = path.read_bytes()
    monkeypatch.setenv("GLM_API_KEY", "synthetic-stored")

    runtime = resolve_runtime_provider(requested="zai", explicit_base_url=coding)
    assert runtime["base_url"] == coding and runtime["api_key"] == "synthetic-stored"
    proxy = "https://proxy.invalid/example"
    runtime = resolve_runtime_provider(requested="zai", explicit_base_url=proxy)
    assert runtime["base_url"] == proxy and runtime["api_key"] == "synthetic-stored"
    with pytest.raises(zai.AuthError) as exc:
        resolve_runtime_provider(requested="zai")
    assert exc.value.code == "endpoint_confirmation_required"
    monkeypatch.setenv("GLM_BASE_URL", other)
    runtime = resolve_runtime_provider(requested="zai", explicit_api_key="synthetic-explicit")
    assert runtime["base_url"] == other and runtime["api_key"] == "synthetic-explicit"
    runtime = resolve_runtime_provider(requested="zai", explicit_api_key="synthetic-explicit", explicit_base_url=coding)
    assert runtime["base_url"] == coding and runtime["api_key"] == "synthetic-explicit"
    assert not probed and path.read_bytes() == before


def test_explicit_zai_options_take_priority_over_profile_then_shell(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.runtime_provider import resolve_runtime_provider

    home, probed = zai_home
    coding, region, generic = (entry[1] for entry in zai.ZAI_ENDPOINTS[:3])
    path, _ = _write_old_endpoint(home)
    before = path.read_bytes()
    monkeypatch.setenv("GLM_API_KEY", "synthetic-shell")
    monkeypatch.setenv("GLM_BASE_URL", generic)
    monkeypatch.setattr("hermes_cli.config.load_env",
                        lambda: {"GLM_API_KEY": "synthetic-profile", "GLM_BASE_URL": region})

    runtime = resolve_runtime_provider(requested="zai", explicit_base_url=coding)
    assert runtime["base_url"] == coding and runtime["api_key"] == "synthetic-profile"
    runtime = resolve_runtime_provider(requested="zai", explicit_api_key="synthetic-explicit")
    assert runtime["base_url"] == region and runtime["api_key"] == "synthetic-explicit"
    assert not probed and path.read_bytes() == before


def test_endpoint_logs_exclude_private_route_details(zai_home, monkeypatch, caplog):
    import logging

    from hermes_cli import auth, auth_zai_kimi as zai

    route = "https://example.invalid/private-route-marker"
    cached = {"base_url": route, "key_hash": "sample", "probe_order": "operator-confirmed"}
    monkeypatch.setattr(zai, "_saved_zai_endpoint", lambda: cached)
    monkeypatch.setattr(zai, "_zai_probe_outcomes", {})
    monkeypatch.setattr(auth, "detect_zai_endpoint", lambda *_: None)
    with caplog.at_level(logging.DEBUG, logger=zai.logger.name):
        assert zai._zai_cached_endpoint("sample", "") == (route, route)
        assert zai._zai_probe_and_persist("sample", "sample", "flight", route) == route
    assert "private-route-marker" not in caplog.text


@pytest.mark.parametrize("source", ["inline", "key_env", "ambient", "alias", "base_url", "env_url"])
def test_zai_static_fallback_never_probes_or_binds_a_key(zai_home, monkeypatch, source):
    from hermes_cli import auth_zai_kimi as zai, fallback_check

    _, probed = zai_home
    entry = {"provider": "glm" if source == "alias" else "zai", "model": "glm-5"}
    if source == "ambient":
        monkeypatch.setenv("GLM_API_KEY", "synthetic-static")
    elif source == "key_env":
        monkeypatch.setenv("FALLBACK_GLM_KEY", "synthetic-static")
        entry["key_env"] = "FALLBACK_GLM_KEY"
    else:
        entry["api_key"] = "synthetic-static"
    if source == "base_url":
        entry["base_url"] = zai.ZAI_ENDPOINTS[0][1]
    if source == "env_url":
        monkeypatch.setenv("GLM_BASE_URL", zai.ZAI_ENDPOINTS[0][1])

    direct = fallback_check.check_entry_static(entry)
    result, = fallback_check.run_checks([entry], live=False)
    assert direct.status == result.status == "ready (static)"
    assert not probed and not zai._saved_zai_endpoint()
    assert "synthetic-static" not in repr(result)


def test_zai_static_fallback_preserves_binding_and_restores_live_detection(zai_home):
    from hermes_cli import auth_zai_kimi as zai, fallback_check
    from hermes_cli.runtime_provider import resolve_runtime_provider

    home, probed = zai_home
    path, _ = _write_old_endpoint(home)
    before = path.read_bytes()
    entry = {"provider": "zai", "model": "glm-5", "api_key": "synthetic-next"}
    assert fallback_check.check_entry_static(entry).status == "auth"
    assert not probed and before == path.read_bytes()

    coding = zai.ZAI_ENDPOINTS[0][1]
    zai.confirm_zai_endpoint("synthetic-original", coding)
    before = path.read_bytes()
    probed.clear()
    results = fallback_check.run_checks([entry, dict(entry, api_key="synthetic-original")], live=False)
    assert all(result.ready for result in results)
    assert not probed and before == path.read_bytes()
    runtime = resolve_runtime_provider(requested="zai", explicit_api_key="synthetic-next")
    assert probed and runtime["base_url"] == coding


@pytest.mark.parametrize("route_type", ["bound", "base_url", "env_url", "url_only", "proxy_only", "key_env"])
def test_zai_live_and_swap_use_the_same_selected_key_and_endpoint(zai_home, monkeypatch, route_type):
    from agent import auxiliary_client
    from agent.route_binding import resolve_route_entry_client
    from hermes_cli import auth_zai_kimi as zai, fallback_check

    home, probed = zai_home
    expected_url = "https://proxy.invalid/v1" if route_type == "proxy_only" else zai.ZAI_ENDPOINTS[0][1]
    expected_key = "synthetic-explicit"
    monkeypatch.setenv("GLM_API_KEY", "synthetic-other")
    entry = {"provider": "zai", "model": "glm-5", "api_key": expected_key}
    if route_type in ("bound", "key_env"):
        _write_old_endpoint(home)
        zai.confirm_zai_endpoint(expected_key, expected_url)
        probed.clear()
        if route_type == "key_env":
            monkeypatch.setenv("FALLBACK_GLM_KEY", entry.pop("api_key"))
            entry["key_env"] = "FALLBACK_GLM_KEY"
    elif route_type == "env_url":
        monkeypatch.setenv("GLM_BASE_URL", expected_url)
    else:
        _write_old_endpoint(home)
        entry["base_url"] = expected_url
        if route_type in ("url_only", "proxy_only"):
            entry.pop("api_key")
            expected_key = "synthetic-other"
    state = home / "auth.json"
    before = state.read_bytes() if state.exists() else None
    route = resolve_route_entry_client(entry, "zai", "glm-5")
    assert not probed
    assert str(route.client.base_url).rstrip("/") == expected_url
    assert route.client.api_key == expected_key
    route.client.close()

    calls = []

    def complete(client, *args, **kwargs):
        from types import SimpleNamespace
        calls.append(str(client.base_url).rstrip("/"))
        assert client.api_key == expected_key
        return SimpleNamespace(model="glm-5", choices=[SimpleNamespace(
            message=SimpleNamespace(content="OK"), finish_reason="stop")])

    monkeypatch.setattr(auxiliary_client, "_create_with_progress_once", complete)
    result, = fallback_check.run_checks([entry], live=True)
    assert result.inference_ready, result.error
    assert calls == [expected_url] and not probed
    if before is not None:
        assert state.read_bytes() == before


def test_zai_live_without_binding_never_guesses_a_billing_plan(zai_home, monkeypatch):
    from agent import auxiliary_client
    from hermes_cli import fallback_check

    _, probed = zai_home
    entry = {"provider": "zai", "model": "glm-5", "api_key": "synthetic-explicit"}
    monkeypatch.setattr(auxiliary_client, "_create_with_progress_once",
                        lambda *a, **k: pytest.fail("unselected live endpoint"))
    result, = fallback_check.run_checks([entry], live=True)
    assert not result.ready and "GLM_BASE_URL" in result.error
    assert not probed and result.latency_ms is None


def test_dynamic_zai_key_requires_an_operator_selected_endpoint(zai_home, monkeypatch):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.auth import PROVIDER_REGISTRY

    _, probed = zai_home
    pconfig = PROVIDER_REGISTRY["zai"]

    def key():
        pytest.fail("the resolver must not execute a dynamic credential source")

    with pytest.raises(zai.AuthError, match="GLM_BASE_URL"):
        zai.resolve_explicit_zai_route(pconfig, key, "")
    coding = zai.ZAI_ENDPOINTS[0][1]
    monkeypatch.setenv("GLM_BASE_URL", coding)
    assert zai.resolve_explicit_zai_route(pconfig, key, "") == (key, coding)
    assert not probed


@pytest.mark.parametrize("url", ["file:///invalid", "https:///missing-host", "https://proxy.invalid:bad/v1",
                                 "https://user@proxy.invalid/v1", "http://localhost.proxy.invalid/v1",
                                 "http://127.0.0.1.proxy.invalid/v1", "http://0.0.0.0/v1", "http://10.0.0.2/v1",
                                 "http://[::]/v1", "http://localhost@proxy.invalid/v1"])
def test_invalid_zai_proxy_never_resolves_a_stored_secret(zai_home, monkeypatch, url):
    from hermes_cli import auth_zai_kimi as zai
    from hermes_cli.auth import PROVIDER_REGISTRY

    _, probed = zai_home
    monkeypatch.setattr("hermes_cli.auth._resolve_api_key_provider_secret",
                        lambda *a: pytest.fail("invalid proxy must not read the key"))
    with pytest.raises(zai.AuthError) as exc:
        zai.resolve_explicit_zai_route(PROVIDER_REGISTRY["zai"], "", url)
    assert exc.value.code == "invalid_endpoint" and not probed


@pytest.mark.parametrize("route_type", ["cli", "fallback", "env", "key_url", "dynamic", "alias"])
def test_remote_http_zai_rejected_before_credentials_or_transport(zai_home, monkeypatch, route_type):
    from agent import auxiliary_client
    from agent.route_binding import resolve_route_entry_client
    from hermes_cli import auth, auth_zai_kimi as zai
    from hermes_cli.runtime_provider import resolve_runtime_provider

    home, probed = zai_home
    path, _ = _write_old_endpoint(home)
    before = path.read_bytes()
    proxy = "http://proxy.invalid/v1"
    monkeypatch.setenv("GLM_API_KEY", "synthetic-stored")
    monkeypatch.setattr(auth, "_resolve_api_key_provider_secret", lambda *a: pytest.fail("read stored key"))
    monkeypatch.setattr(auxiliary_client, "_create_openai_client", lambda **kw: pytest.fail("built transport"))
    with pytest.raises(zai.AuthError) as exc:
        if route_type == "fallback":
            resolve_route_entry_client({"base_url": proxy}, "zai", "glm-5")
        elif route_type == "env":
            monkeypatch.setenv("GLM_BASE_URL", proxy)
            auth.resolve_api_key_provider_credentials("zai")
        elif route_type == "dynamic":
            monkeypatch.setenv("GLM_BASE_URL", proxy)
            auxiliary_client.resolve_provider_client("zai", model="glm-5", explicit_api_key=lambda: "fixture")
        else:
            resolve_runtime_provider(requested="glm" if route_type == "alias" else "zai", explicit_base_url=proxy,
                                     explicit_api_key="synthetic-explicit" if route_type == "key_url" else None)
    assert exc.value.code == "invalid_endpoint"
    assert not probed and path.read_bytes() == before


@pytest.mark.parametrize("url", ["https://proxy.invalid/v1", "http://127.0.0.1:1234/v1",
                                 "http://localhost:1234/v1", "http://[::1]:1234/v1"])
def test_zai_proxy_keeps_selected_url_and_key_at_transport(zai_home, monkeypatch, url):
    import httpx

    from agent.process_bootstrap import _get_proxy_for_base_url
    from agent.route_binding import resolve_route_entry_client

    home, probed = zai_home
    path, _ = _write_old_endpoint(home)
    before = path.read_bytes()
    monkeypatch.setenv("GLM_API_KEY", "synthetic-stored")
    monkeypatch.setenv("HGNULL_ALLOWED_EGRESS_HOSTS", "proxy.invalid")
    calls = []

    def respond(_transport, request):
        calls.append((str(request.url), request.headers.get("Authorization") == "Bearer synthetic-stored"))
        return httpx.Response(200, json={"id": "test", "model": "glm-5", "choices": []})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    if url.startswith("http:"):
        monkeypatch.setenv("HTTP_PROXY", "http://outbound.invalid:8080")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        from hermes_cli.auth_constants import AuthError
        with pytest.raises(AuthError, match="loopback"):
            resolve_route_entry_client({"base_url": url}, "zai", "glm-5")
        monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,::1")
        assert _get_proxy_for_base_url(url) is None
    route = resolve_route_entry_client({"base_url": url}, "zai", "glm-5")
    with route.client as client:
        client.chat.completions.create(model="glm-5", messages=[])
    assert calls == [(url + "/chat/completions", True)]
    assert not probed and path.read_bytes() == before


@pytest.mark.parametrize("legacy", [False, True])
def test_invalid_zai_custom_picker_url_never_saved_or_probed(zai_home, monkeypatch, capsys, legacy):
    from hermes_cli import model_setup_flows as flows

    home, probed = zai_home
    if legacy:
        path, _ = _write_old_endpoint(home)
        before = path.read_bytes()
    monkeypatch.setattr(flows, "_ensure_flow_api_key", lambda *a: ("", "synthetic-stored", False))
    monkeypatch.setattr(flows, "_env_base_url", lambda _: "")
    monkeypatch.setattr("hermes_cli.config.load_config", dict)
    monkeypatch.setattr("hermes_cli.config.save_env_value", lambda *a: pytest.fail("saved insecure URL"))
    monkeypatch.setattr("hermes_cli.auth._save_auth_store", lambda *a: pytest.fail("saved endpoint binding"))
    monkeypatch.setattr("hermes_cli.main_provider_setup._prompt_provider_choice",
                        lambda choices, **kwargs: choices.index("Custom proxy URL"))
    monkeypatch.setattr(flows, "_ask", lambda *a, **k: "http://proxy.invalid/private")
    monkeypatch.setattr(flows, "_api_key_provider_model_list", lambda *a: pytest.fail("attempted catalog probe"))
    flows._model_flow_api_key_provider({}, "zai")
    output = capsys.readouterr().out
    assert "Use HTTPS for Z.AI" in output and "direct loopback" in output
    assert "proxy.invalid" not in output and "synthetic-stored" not in output
    assert not probed
    if legacy:
        assert path.read_bytes() == before


def test_zai_loopback_normalizes_case_without_dns_or_proxy(zai_home, monkeypatch):
    from hermes_cli.auth_zai_kimi import validate_zai_endpoint

    for key in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    for url in ("HTTP://LOCALHOST:8080/v1", "http://127.0.0.2/v1", "http://[0:0:0:0:0:0:0:1]/v1"):
        assert validate_zai_endpoint(url) == url


@pytest.mark.parametrize("source", ["binding", "pool", "model", "aux_pool", "aux_session"])
def test_zai_rejects_plaintext_persisted_routes(zai_home, monkeypatch, source):
    from types import SimpleNamespace
    from agent import auxiliary_client
    from hermes_cli import auth, auth_zai_kimi as zai, runtime_provider as runtime

    home, probed = zai_home
    url = "http://proxy.invalid/v1"
    key = "synthetic-stored"
    row = SimpleNamespace(runtime_api_key=key, runtime_base_url=url, provider="zai", source="manual")
    pconfig = auth.PROVIDER_REGISTRY["zai"]
    monkeypatch.setattr(auxiliary_client, "_create_openai_client", lambda **kw: pytest.fail("built transport"))
    if source in {"aux_pool", "aux_session"}:
        monkeypatch.setattr("hermes_cli.auth_plugin_providers.canonical_registry_rows", lambda: [("zai", pconfig)])
        monkeypatch.setattr(auxiliary_client, "_select_pool_entry", lambda *a: (True, row))
        monkeypatch.setattr(auxiliary_client, "_get_aux_model_for_provider", lambda *_: "glm-5")
        monkeypatch.setattr(auxiliary_client, "_is_provider_unhealthy", lambda *_: False)
        if source == "aux_session":
            row.runtime_base_url = pconfig.inference_base_url
            monkeypatch.setattr(auxiliary_client, "_normalize_main_runtime",
                                lambda *_: {"provider": "zai", "base_url": url})
        assert auxiliary_client._resolve_api_key_provider() == (None, None)
        assert not probed
        return
    with pytest.raises(zai.AuthError) as exc:
        if source == "binding":
            cached = {"base_url": url, "probe_order": "operator-confirmed",
                      "key_hash": persistent_digest(key, purpose="zai-endpoint")}
            store = {"version": 1, "providers": {"zai": {"detected_endpoint": cached}}}
            (home / "auth.json").write_text(json.dumps(store), encoding="utf-8")
            monkeypatch.setenv("GLM_API_KEY", key)
            auth.resolve_api_key_provider_credentials("zai")
        elif source in {"pool", "model"}:
            if source == "model":
                row.runtime_base_url = pconfig.inference_base_url
            runtime._resolve_runtime_from_pool_entry(provider="zai", requested_provider="zai", entry=row,
                                                     model_cfg={"provider": "zai", "base_url": url})
    assert exc.value.code == "invalid_endpoint" and not probed


@pytest.mark.parametrize("route", ["runtime", "without_pool", "aux_session"])
def test_selected_zai_route_ignores_unused_plaintext_environment_url(zai_home, monkeypatch, route):
    from agent import auxiliary_client
    from hermes_cli import auth, runtime_provider as runtime

    home, probed = zai_home
    path, _ = _write_old_endpoint(home)
    before = path.read_bytes()
    selected = "https://selected.invalid/v1"
    model = {"provider": "zai", "base_url": selected + "/", "default": "glm-5"}
    monkeypatch.setenv("GLM_API_KEY", "synthetic-stored")
    monkeypatch.setenv("GLM_BASE_URL", "http://unused.invalid/v1")
    monkeypatch.setattr(runtime, "_get_model_config", lambda: model)
    if route == "without_pool":
        monkeypatch.setattr(runtime, "load_pool", lambda *_: None)
    if route == "aux_session":
        pconfig = auth.PROVIDER_REGISTRY["zai"]
        monkeypatch.setattr("hermes_cli.auth_plugin_providers.canonical_registry_rows", lambda: [("zai", pconfig)])
        monkeypatch.setattr(auxiliary_client, "_select_pool_entry", lambda *a: (False, None))
        monkeypatch.setattr(auxiliary_client, "_get_aux_model_for_provider", lambda *_: "glm-5")
        monkeypatch.setattr(auxiliary_client, "_is_provider_unhealthy", lambda *_: False)
        monkeypatch.setattr(auxiliary_client, "_normalize_main_runtime", lambda *_: model)
        client, _ = auxiliary_client._resolve_api_key_provider()
        with client:
            assert str(client.base_url).rstrip("/") == selected
            assert client.api_key == "synthetic-stored"
    else:
        resolved = runtime.resolve_runtime_provider(requested="zai")
        assert resolved["base_url"] == selected and resolved["api_key"] == "synthetic-stored"
    assert not probed and path.read_bytes() == before


@pytest.mark.parametrize("configured_provider", ["zai", "deepseek"])
def test_only_selected_zai_url_is_validated_before_credentials(zai_home, monkeypatch, configured_provider):
    from hermes_cli import auth, runtime_provider as runtime

    _, probed = zai_home
    model_url = "http://model.invalid/v1" if configured_provider == "zai" else "https://other.invalid/v1"
    model = {"provider": configured_provider, "default": "glm-5", "base_url": model_url}
    monkeypatch.setenv("GLM_BASE_URL", "http://env.invalid/v1")
    monkeypatch.setattr(runtime, "load_pool", lambda *_: None)
    monkeypatch.setattr(runtime, "_get_model_config", lambda: model)
    monkeypatch.setattr(auth, "_resolve_api_key_provider_secret", lambda *a: pytest.fail("read secret"))
    if configured_provider == "zai":
        monkeypatch.setattr(auth, "provider_env_base_url", lambda *_: pytest.fail("read an unused URL"))
    with pytest.raises(auth.AuthError) as exc:
        runtime.resolve_runtime_provider(requested="zai")
    assert exc.value.code == "invalid_endpoint" and not probed


@pytest.mark.parametrize("route", ["env", "pool", "session", "legacy", "custom"])
def test_discovery_skips_rejected_zai_and_uses_next_providers_own_credentials(zai_home, monkeypatch, route):
    from types import SimpleNamespace
    from agent import auxiliary_client as aux
    from hermes_cli import auth

    home, probed = zai_home
    rejected = "http://rejected.invalid/v1"
    monkeypatch.setenv("GLM_API_KEY", "synthetic-first")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-second")
    if route == "legacy":
        _write_old_endpoint(home)
    else:
        monkeypatch.setenv("GLM_BASE_URL", rejected)
    rows = [(p, auth.PROVIDER_REGISTRY[p]) for p in ("zai", "deepseek")]
    monkeypatch.setattr("hermes_cli.auth_plugin_providers.canonical_registry_rows", lambda: rows)
    monkeypatch.setattr(aux, "_is_provider_unhealthy", lambda *_: False)
    monkeypatch.setattr(aux, "_get_aux_model_for_provider", lambda provider: provider + "-fixture")
    for name in ("_try_openrouter", "_try_nous", "_try_custom_endpoint"):
        monkeypatch.setattr(aux, name, lambda: (None, None))
    runtime = {"provider": "zai", "base_url": rejected} if route == "session" else {}
    monkeypatch.setattr(aux, "_normalize_main_runtime", lambda *_: runtime)
    row = SimpleNamespace(provider="zai", runtime_api_key="synthetic-pool",
                          runtime_base_url=rejected if route == "pool" else "https://pool.invalid/v1")
    monkeypatch.setattr(aux, "_select_pool_entry", lambda provider, *_:
                        (True, row) if provider == "zai" and route in ("pool", "session") else (False, None))
    built = []

    def build(**kwargs):
        built.append(kwargs["base_url"])
        return SimpleNamespace(**kwargs)

    monkeypatch.setattr(aux, "_create_openai_client", build)
    if route == "custom":
        client, _ = aux.resolve_provider_client("custom", model="fixture")
    else:
        client, _, label = aux._try_discovery_chain()
        assert label == "api-key"
    assert client._hermes_aux_backend_provider == "deepseek"
    assert client.api_key == "synthetic-second"
    assert built == [rows[1][1].inference_base_url] and not probed


def test_discovery_preserves_unrelated_auth_failures(zai_home, monkeypatch):
    from agent import auxiliary_client as aux
    from hermes_cli import auth

    monkeypatch.setattr("hermes_cli.auth_plugin_providers.canonical_registry_rows",
                        lambda: [("zai", auth.PROVIDER_REGISTRY["zai"])])
    monkeypatch.setattr(aux, "_select_pool_entry", lambda *_: (False, None))
    monkeypatch.setattr(aux, "_is_provider_unhealthy", lambda *_: False)
    monkeypatch.setattr(aux, "_get_aux_model_for_provider", lambda *_: "fixture")

    def fail(*a, **k):
        raise auth.AuthError("fixture", provider="zai", code="unexpected_failure")

    monkeypatch.setattr(auth, "resolve_api_key_provider_credentials", fail)
    with pytest.raises(auth.AuthError, match="fixture"):
        aux._resolve_api_key_provider()
