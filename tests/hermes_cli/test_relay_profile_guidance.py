"""Public relay and profile recovery guidance from classified failures."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import Request

from hermes_cli import gateway_connections_ssh_remote as remote
from hermes_cli import webapp_relay_target as reach
from hermes_cli.gateway_connections_ssh_transport import SshReachError
from hermes_cli.web_routers import profiles, webapp_relay_proxy as proxy
from persistence import DeclarativeDrift


def test_reconnect_message_returns_remote_platform_advice_for_chained_refusal():
    with pytest.raises(reach.Unreachable) as refusal:
        raise reach.Unreachable("private-example-marker") from remote.UnsupportedRemotePlatform()
    assert proxy._reconnect_message(refusal.value) == remote.UnsupportedRemotePlatform.advice


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["local", "remote", "other"])
@pytest.mark.parametrize("during_send", [False, True])
async def test_relay_platform_refusal_retains_cause_and_hides_provider_text(monkeypatch, failure, during_send):
    marker = "private-example-marker"
    if failure == "remote":
        with pytest.raises(SshReachError) as caught:
            remote.probe_remote_platform(SimpleNamespace(exec=lambda _: f"{marker}\nexample-arch"))
        reason = caught.value
    else:
        reason = SshReachError("unsupported-platform" if failure == "local" else "unknown", marker)
    monkeypatch.setattr(reach, "_entry", lambda _: {"kind": "ssh"})
    monkeypatch.setattr(reach.reach, "resolve_target", Mock(side_effect=reason))
    with pytest.raises(reach.Unreachable) as refusal:
        reach._resolve("example", "", False)
    assert refusal.value.__cause__ is reason

    blocked = AsyncMock(side_effect=refusal.value)
    monkeypatch.setattr(proxy, "_resolve", AsyncMock(return_value=object()) if during_send else blocked)
    monkeypatch.setattr(proxy, "_send", blocked)
    request = Request({"type": "http", "method": "GET", "path": "/api/relay/example/api/profiles",
                       "headers": [], "app": SimpleNamespace(state=SimpleNamespace())})
    result = await proxy.relay_http(request, "example", "api/profiles")
    body = json.loads(result.body)
    assert result.status_code == 409 and body["error"] == "relay_reconnect"
    detail = body["detail"]
    assert marker not in detail
    assert ("Windows" in detail) == (failure == "local")
    assert ("ControlMaster" in detail) == (failure == "local")
    assert ("Linux" in detail and "macOS" in detail) == (failure == "remote")
    assert ("Settings" in detail) == (failure == "other")


@pytest.mark.parametrize("failure", ["owned", "unowned", "unknown"])
def test_profile_reads_offer_restart_only_for_owned_drift(monkeypatch, tmp_path, caplog, failure):
    import persistence_assembly
    import tui_gateway

    marker = "private-store-marker"
    targets = [("worker", tmp_path)]
    monkeypatch.setattr(tui_gateway, "server", Mock(), raising=False)
    monkeypatch.setattr(profiles, "_profile_read_warned", set())
    monkeypatch.setattr(profiles, "_profile_targets", lambda *_: targets)
    monkeypatch.setattr(profiles, "_scoped_profile_targets", lambda *_: targets)
    db = SimpleNamespace(exists=lambda: True, stat=lambda: SimpleNamespace(st_size=1))
    monkeypatch.setattr(profiles, "_profile_state_db", lambda _: db)
    monkeypatch.setattr(profiles, "_sidebar_db_fingerprint", lambda _: ())
    monkeypatch.setattr(profiles, "_sidebar_profile_cache_get", lambda _: None)
    monkeypatch.setattr(profiles, "_corrupt_profile_stores", lambda _: {})
    monkeypatch.setattr(profiles, "subagent_listing_scope", lambda *a, **k: (False, None))

    if failure == "unknown":
        error = RuntimeError(f"Restart the gateway {marker}")
    else:
        error = DeclarativeDrift(marker)
    monkeypatch.setattr(persistence_assembly, "open_persistence_reader", Mock(side_effect=error))
    admin = Mock()
    admin.reconcile_drift_for_browse.side_effect = DeclarativeDrift(marker, owned=failure == "owned")
    monkeypatch.setattr(persistence_assembly, "open_store_admin", Mock(return_value=admin))
    projects = profiles.get_profiles_projects_tree.__wrapped__()
    sidebar = profiles._sidebar_sessions_payload.__wrapped__()
    assert sidebar["errors"] == projects["errors"]
    assert sidebar["recents"]["failed"] and "sessions" not in sidebar["recents"]
    error, = projects["errors"]
    assert error["profile"] == "worker"
    if failure == "owned":
        assert "Restart the gateway serving this profile" in error["error"]
    else:
        assert error["error"] == "Could not read the profile session store."
    assert marker not in error["error"] + caplog.text
