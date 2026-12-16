"""Regression checks for dashboard host, path and redirect selection."""

import socket
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException


@pytest.fixture
def profile_root(monkeypatch, tmp_path):
    root = tmp_path / "home"
    work = root / "profiles" / "work"
    work.mkdir(parents=True)
    (work / "config.yaml").write_text("{}")
    monkeypatch.setenv("HGNULL_HOME", str(root))
    return root


def test_session_and_memory_use_registered_profiles(profile_root):
    from hermes_cli.memory_oauth import _scope_to_profile
    from hermes_cli.web_server_sessions import _session_db_path_for_profile
    from hermes_constants import get_hermes_home

    work = profile_root / "profiles" / "work"
    assert _session_db_path_for_profile("Work") == work / "state.db"
    with _scope_to_profile("work"):
        assert get_hermes_home() == work
    assert get_hermes_home() == profile_root
    for selection in ("../work", "missing", "work/child"):
        with pytest.raises(HTTPException):
            _session_db_path_for_profile(selection)
        with pytest.raises(HTTPException):
            with _scope_to_profile(selection):
                pytest.fail("unknown home entered")


@pytest.mark.require_symlinks
def test_session_and_memory_refuse_external_profile_links(profile_root, tmp_path):
    from hermes_cli.memory_oauth import _scope_to_profile
    from hermes_cli.web_server_sessions import _session_db_path_for_profile

    outside = tmp_path / "other"
    outside.mkdir()
    (outside / "config.yaml").write_text("{}")
    (profile_root / "profiles" / "other").symlink_to(outside, target_is_directory=True)
    with pytest.raises(HTTPException):
        _session_db_path_for_profile("other")
    with pytest.raises(HTTPException):
        with _scope_to_profile("other"):
            pytest.fail("external profile entered")


@pytest.mark.asyncio
async def test_plugin_activation_requires_the_registered_home(profile_root, tmp_path, monkeypatch):
    from hermes_cli.web_routers import dashboard_ui

    monkeypatch.setattr(dashboard_ui, "_require_token", lambda request: None)
    scope = Mock()
    monkeypatch.setattr(dashboard_ui, "_config_profile_scope", scope)
    for home in (tmp_path / "profiles" / "work", profile_root / "profiles" / "default"):
        request = Mock(json=AsyncMock(return_value={"name": "sample", "home": str(home)}))
        with pytest.raises(HTTPException) as exc:
            await dashboard_ui.post_agent_plugin_activate(request)
        assert exc.value.status_code == 400
    scope.assert_not_called()


@pytest.mark.require_symlinks
def test_dashboard_asset_links(tmp_path):
    from hermes_cli.web_paths import asset_path

    root = tmp_path / "public"
    root.mkdir()
    (root / "styles.css").touch()
    (root / "outside").symlink_to(tmp_path, target_is_directory=True)
    assert asset_path(root, "styles.css") == root.resolve() / "styles.css"
    with pytest.raises(HTTPException):
        asset_path(root, "outside/secret.txt")


def test_chat_parent_references(tmp_path, monkeypatch):
    from hermes_cli.web_routers.chat_workspaces import resolve_chat_cwd

    root = tmp_path / "public"
    root.mkdir()
    check = Mock()
    monkeypatch.setattr("hermes_cli.web_server_files._hosted_fs_read_guard", check)
    with pytest.raises(HTTPException):
        resolve_chat_cwd(str(root / ".."))
    check.assert_not_called()
    assert resolve_chat_cwd(str(root)) == str(root.resolve())
    check.assert_called_once_with(root.resolve())


@pytest.mark.asyncio
@pytest.mark.parametrize("target,expected", [
    ("/sessions?view=mine&tab=1", {"next": ["/sessions?view=mine&tab=1"]}),
    ("//other.invalid/path", {}),
    ("%2F%2Fother.invalid", {}),
])
async def test_password_login_keeps_next_in_query_only(target, expected, monkeypatch):
    from hermes_cli.dashboard_auth import routes

    monkeypatch.setattr(routes, "_refuse_private_launch_browser_login", lambda req: None)
    monkeypatch.setattr(routes, "_public_host_redirect", lambda req: None)
    monkeypatch.setattr(routes, "_prefix", lambda req: "/mounted")
    monkeypatch.setattr(routes, "get_provider", lambda provider: SimpleNamespace(supports_password=True))
    response = await routes.auth_login(Mock(), "local", target)
    location = urlsplit(response.headers["location"])
    assert not location.netloc and not location.scheme
    assert location.path == "/mounted/login"
    assert parse_qs(location.query) == expected


def test_wildcard_resolution_only_probes_concrete_hosts(monkeypatch):
    from hermes_cli import web_server_lifecycle, web_server_port_holder, webapp_access

    interface = SimpleNamespace(family=socket.AF_INET, address="192.0.2.1")
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(net_if_addrs=lambda: {"test": [interface]}))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: [(None, None, None, None, ("0.0.0.0", 0))])
    monkeypatch.setattr(web_server_port_holder, "gateway_port_after_migration", lambda port: None)
    conflict, free = Mock(return_value=False), Mock(return_value=True)
    monkeypatch.setattr(web_server_lifecycle, "_address_bind_conflict", conflict)
    monkeypatch.setattr(webapp_access, "_address_free", free)
    assert not web_server_lifecycle._port_bind_conflict("host.invalid", 9000)
    assert webapp_access._port_free("host.invalid", 9000)
    for probe in (conflict, free):
        assert {call.args[0] for call in probe.call_args_list} == {"127.0.0.1", "192.0.2.1"}

    monkeypatch.setattr(socket, "getaddrinfo", Mock(side_effect=socket.gaierror()))
    assert not webapp_access._port_free("host.invalid", 9000)
