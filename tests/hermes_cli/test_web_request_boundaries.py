"""Dashboard checks use only mock destinations, terminal drivers and disposable files."""

from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from hermes_cli import web_outbound
from hermes_cli.web_routers import config_env, files, profiles
from utils.url_safety import SSRFConnectionBlocked


@pytest.mark.asyncio
async def test_profile_terminal_starts_fixed_program(monkeypatch, tmp_path):
    monkeypatch.setattr("hermes_cli.profiles._get_profiles_root", lambda: tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    (work / "config.yaml").write_text("{}")
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(profiles.sys, "platform", "linux")
    monkeypatch.setattr(profiles.subprocess, "call", lambda *a, **k: 0)
    launch = Mock()
    monkeypatch.setattr(profiles.subprocess, "Popen", launch)
    for name in ("bad\n", "a b", "../dir", "-flag", "empty", "unknown"):
        with pytest.raises(HTTPException):
            await profiles.open_profile_terminal_endpoint(name)
    launch.assert_not_called()
    await profiles.open_profile_terminal_endpoint("work")
    launch.assert_called_once_with(["x-terminal-emulator", "-e", "hgnull", "--profile", "work", "setup"])


def test_connect_time_validation_enforces_each_answer(monkeypatch):
    answers = ["8.8.8.8"]
    monkeypatch.setattr(web_outbound.socket, "getaddrinfo",
                        lambda *a, **k: [(None, None, None, None, (ip, 443)) for ip in answers])
    backend = web_outbound._DashboardBackend(None)
    assert backend._connect_ips("fal.media", 443) == answers
    for private in ("127.0.0.1", "::ffff:127.0.0.1", "10.1.1.1", "169.254.169.254"):
        answers[:] = ["8.8.8.8", private]
        with pytest.raises(SSRFConnectionBlocked):
            backend._connect_ips("fal.media", 443)


def test_probe_private_access_requires_saved_endpoint(monkeypatch):
    monkeypatch.setattr(web_outbound.socket, "getaddrinfo",
                        lambda *a, **k: [(None, None, None, None, ("127.0.0.1", 8000))])
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: {
        "model": {"base_url": "http://localhost:8000/v1"}})
    private = web_outbound._DashboardBackend("http://localhost:8000/v1")
    assert private._connect_ips("localhost", 8000) == ["127.0.0.1"]
    with pytest.raises(SSRFConnectionBlocked):
        private._connect_ips("localhost", 8001)
    for base in ("http://localhost:8000/other", "http://example.test:8000/v1"):
        with pytest.raises(SSRFConnectionBlocked):
            web_outbound._DashboardBackend(base)._connect_ips(web_outbound.dashboard_url(base).host, 8000)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://user@host.test", "file:///test", "https://x.test?q=1", "https://x.test/#a"])
async def test_model_probe_rejects_non_base_urls_before_dispatch(url, monkeypatch):
    monkeypatch.setattr(config_env, "_endpoint_probe_client", lambda *a: pytest.fail("unexpected request"))
    with pytest.raises(HTTPException):
        await config_env._probe_openai_compatible_models(url, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://user@fal.run/img", "https://fal.run:9000/img", "https://fal.run.other/img"])
async def test_media_rejects_ambiguous_destinations_before_dispatch(url, monkeypatch):
    monkeypatch.setattr(web_outbound.httpx.AsyncClient, "get", lambda *a: pytest.fail("unexpected request"))
    with pytest.raises(HTTPException):
        await files._media_proxy_get(url)


@pytest.mark.asyncio
async def test_local_probe_explains_prior_save_and_keeps_discovered_route(monkeypatch):
    from hermes_cli.web_models import CustomEndpointUpdate
    import httpx

    base = "http://127.0.0.1:8123"
    request = CustomEndpointUpdate(name="work", model="test-model", base_url=base)
    cfg = {}
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: cfg)
    seen = []

    def transport(saved):
        backend = web_outbound._DashboardBackend(saved)

        def reply(req):
            backend._connect_ips(req.url.host, req.url.port)
            seen.append(req.url.path)
            if req.method == "POST":
                return httpx.Response(501)
            if req.url.path == "/models":
                return httpx.Response(404)
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})

        return httpx.MockTransport(reply)

    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    response = await config_env.validate_custom_endpoint(request)
    assert not response["reachable"] and "save" in response["message"] and not seen
    cfg["providers"] = {"work": {"base_url": base}}
    response = await config_env.validate_custom_endpoint(request)
    assert seen == ["/models"] and not response["ok"] and "fallback" in response["message"]
    cfg["providers"]["alternate"] = {"base_url": base + "/v1"}
    seen.clear()
    response = await config_env.validate_custom_endpoint(request)
    assert seen == ["/models", "/v1/models", "/v1/chat/completions"]
    assert not response["ok"] and "501" in response["message"]


@pytest.mark.require_symlinks
def test_assets_and_local_writes_fail_closed_when_parent_changes(tmp_path):
    from hermes_cli.web_paths import asset_path, save_text

    root = tmp_path.resolve()
    parent = root / "assets"
    parent.mkdir()
    target = parent / "app.css"
    target.write_text("before")
    checked = asset_path(parent, "app.css")
    old = target.stat()
    outside = root / "private"
    outside.mkdir()
    (outside / target.name).write_text("private")
    parent.rename(root / "old")
    parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises((OSError, HTTPException)):
        save_text(checked, "changed", old)
    assert (outside / target.name).read_text() == "private"
    with pytest.raises(HTTPException):
        asset_path(root / "old", "../private/app.css")


def test_port_probes_use_concrete_addresses(monkeypatch):
    import ipaddress
    import socket
    import sys
    from types import SimpleNamespace
    from hermes_cli.web_server_port_holder import probe_addresses

    interfaces = {"test": [
        SimpleNamespace(family=socket.AF_INET, address="192.0.2.1"),
        SimpleNamespace(family=socket.AF_INET6, address="2001:db8::1"),
    ]}
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(net_if_addrs=lambda: interfaces))
    for wildcard in ("0.0.0.0", "::"):
        addresses = probe_addresses(wildcard)
        assert addresses and all(not ipaddress.ip_address(a).is_unspecified for a in addresses)


@pytest.mark.require_symlinks
def test_download_only_named_archives_in_the_profile_backup_dir(tmp_path, monkeypatch):
    from hermes_cli.web_routers import ops

    root = tmp_path / "backups"
    root.mkdir()
    monkeypatch.setattr(ops, "_dashboard_backup_dir", lambda profile: root)
    good = root / "safe.zip"
    good.touch()
    outside = tmp_path / "private.zip"
    outside.touch()
    linked = root / "alias.zip"
    linked.symlink_to(outside)
    assert ops._dashboard_backup_path(str(good), None) == good.resolve()
    for path in (outside, linked, root / ".." / outside.name):
        with pytest.raises(HTTPException):
            ops._dashboard_backup_path(str(path), None)


def test_oauth_poller_keeps_session_and_exception_details_out_of_logs(monkeypatch, caplog):
    from hermes_cli import web_server_oauth as oauth

    sid = "mock-session-id"
    monkeypatch.setattr(oauth, "_oauth_sessions", {sid: {"status": "pending"}})

    @oauth._oauth_poller("provider")
    def fail(_sid, _state):
        raise ValueError("provider response")

    fail(sid)
    assert "poll failed" in caplog.text
    assert "provider response" not in caplog.text
    assert sid not in caplog.text


@pytest.mark.require_symlinks
def test_web_profile_scope_uses_only_registered_live_homes(monkeypatch, tmp_path):
    from hermes_cli.web_server_profiles import _profile_cli_args, _resolve_profile_dir, checked_profile_id

    root = tmp_path / "profiles"
    monkeypatch.setattr("hermes_cli.profiles._get_profiles_root", lambda: root)
    for home in (root / "work", tmp_path / "outside", root / "work" / "nested"):
        home.mkdir(parents=True)
        (home / "config.yaml").write_text("{}")
    (root / "shortcut").symlink_to(root / "work", target_is_directory=True)
    (root / "escaped").symlink_to(tmp_path / "outside", target_is_directory=True)
    (root / "nested").symlink_to(root / "work" / "nested", target_is_directory=True)
    assert _profile_cli_args("current") == []
    assert _profile_cli_args("default") == ["-p", "default"]
    assert _profile_cli_args("work") == ["-p", "work"]
    assert checked_profile_id("shortcut") == "shortcut"
    assert _resolve_profile_dir("shortcut").resolve() == root / "work"
    for name in ("escaped", "nested", "missing", "../outside", "bad\n", "--help"):
        with pytest.raises(HTTPException):
            _profile_cli_args(name)
        with pytest.raises(HTTPException):
            _resolve_profile_dir(name)
