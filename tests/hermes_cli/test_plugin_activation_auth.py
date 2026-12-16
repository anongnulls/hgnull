"""Cross-process activation must pass gated auth without authorizing other routes (#141878)."""

from __future__ import annotations

import io
import secrets
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway import host_rendezvous
from hermes_cli import plugins, plugins_activation, web_server
from hermes_cli.dashboard_auth import clear_providers, register_provider
from hermes_cli.dashboard_auth.cookies import SESSION_AT_COOKIE
from hermes_cli.dashboard_auth.token_auth import clear_token_routes, register_token_route
from tests.hermes_cli.conftest_dashboard_auth import StubAuthProvider

ACTIVATE = "/api/dashboard/agent-plugins/activate"


@pytest.fixture
def backend(tmp_path, monkeypatch):
    root = tmp_path / "hermes-home"
    secondary = root / "profiles" / "secondary"
    for home in (root, secondary):
        plugin = home / "plugins" / "activation-probe"
        plugin.mkdir(parents=True)
        (home / "config.yaml").write_text(
            "plugins:\n  enabled: [activation-probe]\n", encoding="utf-8")
        (plugin / "plugin.yaml").write_text(
            "name: activation-probe\nversion: '1.0'\n", encoding="utf-8")
        (plugin / "__init__.py").write_text(
            "from hermes_constants import get_hermes_home\n\n"
            "def register(ctx):\n"
            "    (get_hermes_home() / 'activation-marker').write_text('loaded', encoding='utf-8')\n",
            encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HGNULL_HOME", str(root))
    monkeypatch.setenv("HGNULL_GATEWAY_LOCK_DIR", str(tmp_path / "locks"))
    token = secrets.token_urlsafe(32)
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", token)
    monkeypatch.setattr(web_server.app.state, "bound_host", "127.0.0.1", raising=False)
    monkeypatch.setattr(web_server.app.state, "bound_port", 9231, raising=False)
    monkeypatch.setattr(web_server.app.state, "auth_required", True, raising=False)
    plugins._reset_plugin_managers_for_tests()
    register_provider(StubAuthProvider())
    register_token_route("/api/gateway/drain")
    client = TestClient(web_server.app, base_url="http://127.0.0.1:9231")

    def send_to_app(request, timeout=None):
        # Replace only the network transport. The notifier builds its real request,
        # and the app runs all middleware, route validation and plugin discovery.
        response = client.request(
            request.get_method(), request.full_url, content=request.data,
            headers=dict(request.header_items()), follow_redirects=False)
        if response.status_code >= 400:
            raise urllib.error.HTTPError(
                request.full_url, response.status_code, "refused", Message(),
                io.BytesIO(response.content))
        return io.BytesIO(response.content)

    monkeypatch.setattr(urllib.request, "urlopen", send_to_app)
    yield client, root, secondary, token
    client.close()
    plugins._reset_plugin_managers_for_tests()
    clear_providers()
    clear_token_routes()


@pytest.mark.parametrize("gated", [False, True])
@pytest.mark.parametrize("role", [host_rendezvous.ROLE_SERVE, host_rendezvous.ROLE_DESKTOP_SERVE])
@pytest.mark.parametrize("profile", ["default", "secondary"])
def test_notifier_activates_only_the_requested_profile(backend, monkeypatch, gated, role, profile):
    _client, root, secondary, token = backend
    monkeypatch.setattr(web_server.app.state, "auth_required", gated)
    target, other = (root, secondary) if profile == "default" else (secondary, root)
    assert host_rendezvous.publish_record(role, host="127.0.0.1", port=9231, token=token)

    result = plugins_activation.notify_serve_backend("activation-probe", target)

    assert result is not None and result.get("ok") is True, result
    assert result["activation"]["name"] == "activation-probe"
    assert (target / "activation-marker").read_text(encoding="utf-8-sig") == "loaded"
    assert not (other / "activation-marker").exists()


@pytest.mark.require_symlinks
@pytest.mark.parametrize("backend_uses_alias", [False, True])
def test_notifier_normalizes_default_home_alias_before_activation(backend, tmp_path, monkeypatch, backend_uses_alias):
    client, root, secondary, token = backend
    alias = tmp_path / "default-alias"
    alias.symlink_to(root, target_is_directory=True)
    if backend_uses_alias:
        backend_alias = tmp_path / "backend-alias"
        backend_alias.symlink_to(root, target_is_directory=True)
        monkeypatch.setenv("HGNULL_HOME", str(backend_alias))
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)

    # The backend must not follow a link selected by the request.
    response = client.post(ACTIVATE, json={"name": "activation-probe", "home": str(alias)},
                           headers={"X-Hgnull-Session-Token": token})
    assert response.status_code == 400
    assert not (root / "activation-marker").exists()

    result = plugins_activation.notify_serve_backend("activation-probe", alias)
    assert result is not None and result.get("ok") is True
    assert (root / "activation-marker").read_text(encoding="utf-8-sig") == "loaded"
    assert not (secondary / "activation-marker").exists()


def test_process_credential_is_activation_only_and_dashboard_login_still_works(backend, tmp_path):
    client, root, secondary, token = backend
    body = {"name": "activation-probe", "home": str(root)}
    valid = {"X-Hgnull-Session-Token": token}
    rejected_headers = [
        {}, {"X-Hgnull-Session-Token": "stale-token"},
        {"Authorization": f"Bearer {token}"},
        [("X-Hgnull-Session-Token", token), ("X-Hgnull-Session-Token", token)],
        {**valid, "Origin": "http://127.0.0.1:9231"},
    ]
    # Foreign and malformed origins fail before the activation credential check.
    for origin in ("https://example.test", ""):
        assert client.post(ACTIVATE, json=body, headers={**valid, "Origin": origin}).status_code == 403
    for headers in rejected_headers:
        assert client.post(ACTIVATE, json=body, headers=headers).status_code == 401
    assert client.post(ACTIVATE, json=body, params={"token": token}).status_code == 401
    for method, path in [("GET", ACTIVATE), ("PUT", ACTIVATE),
                         ("POST", "/api/env/reveal"), ("POST", "/api/gateway/drain")]:
        assert client.request(method, path, json={}, headers=valid).status_code == 401
    assert client.post("/api/gateway/drain", json={},
                       headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert not (root / "activation-marker").exists()
    assert not (secondary / "activation-marker").exists()

    assert client.post(ACTIVATE, json={**body, "name": ""}, headers=valid).status_code == 400
    assert client.post(ACTIVATE, json={**body, "home": str(tmp_path / "foreign")},
                       headers=valid).status_code == 400
    assert not (root / "activation-marker").exists()

    login = client.get("/auth/login?provider=stub", follow_redirects=False)
    assert login.status_code == 302, login.text
    callback = client.get(login.headers["location"], follow_redirects=False)
    assert callback.status_code == 302
    response = client.post(ACTIVATE, json=body, headers={"Origin": "http://127.0.0.1:9231"})
    assert response.status_code == 200, response.text
    assert (root / "activation-marker").exists()
    assert not (secondary / "activation-marker").exists()
    access_token = client.cookies.get(SESSION_AT_COOKIE)
    client.cookies.clear()
    assert client.post(ACTIVATE, json=body,
                       headers={"Authorization": f"Bearer {access_token}"}).status_code == 200


def test_plugin_load_failure_is_visible_after_successful_gateway_reload(backend, monkeypatch):
    _client, root, _secondary, token = backend
    private_error = f"Fixture registration failed at {root} with token {token}"
    (root / "plugins" / "activation-probe" / "__init__.py").write_text(
        "from hermes_constants import get_hermes_home\n\n"
        "def register(ctx):\n"
        "    (get_hermes_home() / 'activation-marker').write_text('attempted', encoding='utf-8')\n"
        f"    raise RuntimeError({private_error!r})\n",
        encoding="utf-8")
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    monkeypatch.setattr("gateway.control_socket.reload_gateway_plugins",
                        lambda *args, **kwargs: {"reloaded": True, "activations": []})

    response = plugins_activation.notify_serve_backend("activation-probe", root)
    result = plugins_activation.activate_plugin_now("activation-probe", in_process=False)
    hint = plugins_activation.activation_hint(result)

    assert (root / "activation-marker").read_text(encoding="utf-8-sig") == "attempted"
    assert response is not None
    assert response == {"ok": False, "error": "Plugin did not load in the backend"}
    assert result["gateway_reloaded"] is True
    assert result["restart_required"] is False
    assert result["backend_error"] == response["error"]
    assert "backend activation failed" in hint and response["error"] in hint
    assert "nothing of this plugin needs" not in hint
    assert token not in str(response) + str(result) + hint
    assert str(root) not in str(response) + str(result) + hint
    # A bundled platform stays deferred (no activation summary) on purpose: not a failed load.
    assert plugins_activation.notify_serve_backend("telegram", root) == {"ok": True, "activation": None}
    # Nor is a deliberately disabled plugin (``hermes plugins update`` reports activation either way):
    # its placeholder carries the reason in ``.error``, but nothing was loaded, so nothing failed.
    (root / "config.yaml").write_text(
        "plugins:\n  enabled: [activation-probe]\n  disabled: [activation-probe]\n", encoding="utf-8")
    assert plugins_activation.notify_serve_backend("activation-probe", root) == {"ok": True, "activation": None}


@pytest.mark.parametrize("gateway_reloaded", [False, True])
@pytest.mark.parametrize("failure, expected", [
    ("http", "HTTP 401"), ("timeout", "TimeoutError"), ("invalid-response", "ValueError")])
def test_backend_failure_is_visible_independently_of_gateway_reload(
        backend, monkeypatch, caplog, failure, expected, gateway_reloaded):
    _client, root, _secondary, token = backend
    assert plugins_activation.notify_serve_backend("activation-probe", root) is None
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)

    def failed_request(request, timeout=None):
        if failure == "http":
            raise urllib.error.HTTPError(request.full_url, 401, token, Message(), io.BytesIO(token.encode()))
        if failure == "invalid-response":
            return io.BytesIO(b"[]")
        raise TimeoutError(token)

    monkeypatch.setattr(urllib.request, "urlopen", failed_request)
    monkeypatch.setattr("gateway.control_socket.reload_gateway_plugins",
                        lambda *args, **kwargs: {"reloaded": gateway_reloaded, "activations": []})
    # A gateway is installed for this profile, so an unanswered reload still asks for a restart.
    monkeypatch.setattr(plugins_activation, "_gateway_present", lambda: True)
    result = plugins_activation.activate_plugin_now("activation-probe", in_process=False)
    hint = plugins_activation.activation_hint(result)

    assert result["gateway_reloaded"] is gateway_reloaded
    assert result["restart_required"] is not gateway_reloaded
    assert result["backend_error"] == expected
    assert "backend" in hint and expected in hint
    assert "nothing of this plugin needs" not in hint
    if not gateway_reloaded:
        assert "hgnull gateway restart" in hint
    assert token not in str(result) + hint + caplog.text


@pytest.mark.require_symlinks
@pytest.mark.parametrize("role", [host_rendezvous.ROLE_SERVE, host_rendezvous.ROLE_DESKTOP_SERVE])
def test_external_named_link_is_cli_only_and_reports_backend_restart(backend, tmp_path, monkeypatch, role):
    from hermes_cli.profiles import resolve_profile_env

    _client, root, secondary, token = backend
    external = tmp_path / "external"
    secondary.rename(external)
    secondary.symlink_to(external, target_is_directory=True)
    # An owner-created link still works as the CLI's launch spelling.
    assert Path(resolve_profile_env("secondary")) == secondary
    monkeypatch.setenv("HGNULL_HOME", str(secondary))
    assert host_rendezvous.publish_record(role, host="127.0.0.1", port=9231, token=token)
    monkeypatch.setattr("gateway.control_socket.reload_gateway_plugins",
                        lambda *args, **kwargs: {"reloaded": True, "activations": []})

    result = plugins_activation.activate_plugin_now("activation-probe", in_process=False)
    hint = plugins_activation.activation_hint(result)

    assert result["gateway_reloaded"] is True and not result["restart_required"]
    assert "HTTP 404" in result["backend_error"]
    assert not (external / "activation-marker").exists()
    assert not (root / "activation-marker").exists()
    assert "CLI" in hint and "profiles directory" in hint
    assert "Restart" in hint and "Desktop" in hint
    assert "Gateway reloaded" in hint and "gateway restart" not in hint
    assert str(tmp_path) not in hint and token not in hint


@pytest.mark.require_symlinks
def test_registered_alias_to_live_sibling_still_activates(backend):
    _client, root, secondary, token = backend
    alias = root / "profiles" / "alias"
    alias.symlink_to(secondary, target_is_directory=True)
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    result = plugins_activation.notify_serve_backend("activation-probe", alias)
    assert result and result["ok"] is True
    assert (secondary / "activation-marker").exists()
    assert not (root / "activation-marker").exists()


@pytest.mark.require_symlinks
@pytest.mark.parametrize("leaf_alias", [False, True])
def test_named_profile_from_default_launch_alias(backend, monkeypatch, tmp_path, leaf_alias):
    import json
    from hermes_cli.profiles import resolve_profile_env

    client, root, secondary, token = backend
    launch = tmp_path / "launch-root"
    launch.symlink_to(root, target_is_directory=True)
    monkeypatch.setattr("hermes_constants._get_platform_default_hermes_home", lambda: root)
    monkeypatch.setenv("HGNULL_HOME", str(launch))
    selected = secondary
    if leaf_alias:
        selected = root / "profiles" / "work"
        selected.symlink_to(secondary, target_is_directory=True)
    cli_home = Path(resolve_profile_env(selected.name))
    assert cli_home == launch / "profiles" / selected.name
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    response = client.post(ACTIVATE, json={"name": "activation-probe", "home": str(cli_home)},
                           headers={"X-Hgnull-Session-Token": token})
    assert response.status_code == 400
    assert not (secondary / "activation-marker").exists()

    sent = []
    transport = urllib.request.urlopen

    def send(request, **kwargs):
        sent.append(json.loads(request.data)["home"])
        return transport(request, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", send)
    result = plugins_activation.notify_serve_backend("activation-probe", cli_home)
    assert sent == [str(selected)]
    assert result and result["ok"] is True
    assert (secondary / "activation-marker").exists()
    assert not (root / "activation-marker").exists()


def test_notifier_never_rebinds_a_same_named_foreign_profile(backend, tmp_path):
    _client, root, secondary, token = backend
    foreign = tmp_path / "other-root" / "profiles" / secondary.name
    foreign.mkdir(parents=True)
    (foreign / "config.yaml").write_text("{}", encoding="utf-8")
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    result = plugins_activation.notify_serve_backend("activation-probe", foreign)
    assert result == {"ok": False, "error": "HTTP 400"}
    assert not any((path / "activation-marker").exists() for path in (root, secondary, foreign))


@pytest.mark.platforms("linux", "macos")
@pytest.mark.require_symlinks
def test_launch_parent_cannot_redirect_activation_to_another_named_profile(backend, monkeypatch, tmp_path):
    from hermes_constants import get_default_hermes_root, profile_layout_name

    _client, original, secondary, token = backend
    parent = tmp_path / "profiles"
    parent.mkdir()
    root = original.rename(parent / "install")
    target = root / "target"
    target.mkdir()
    (target / "config.yaml").write_text("{}", encoding="utf-8")
    (parent / secondary.name).symlink_to(target, target_is_directory=True)
    launch = tmp_path / "launch"
    launch.symlink_to(root, target_is_directory=True)
    selected = launch / ".." / secondary.name
    monkeypatch.setattr("hermes_constants._get_platform_default_hermes_home", lambda: root)
    monkeypatch.setenv("HGNULL_HOME", str(selected))
    registered = root / "profiles" / secondary.name
    assert selected.samefile(target) and not selected.samefile(registered)
    assert profile_layout_name(selected) == secondary.name
    assert get_default_hermes_root() == root
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    monkeypatch.setattr(plugins_activation, "reload_running_gateway", lambda: {"reloaded": True})

    result = plugins_activation.activate_plugin_now("activation-probe", in_process=False)
    assert not any((path / "activation-marker").exists() for path in (root, target, registered))
    assert result.get("backend_error") == "HTTP 400"


def test_named_profile_with_parent_step_still_activates_selected_home(backend):
    _client, root, secondary, token = backend
    sibling = secondary.parent / "sibling"
    sibling.mkdir()
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    result = plugins_activation.notify_serve_backend("activation-probe", sibling / ".." / secondary.name)
    assert result and result["ok"] is True
    assert (secondary / "activation-marker").exists()
    assert not any((path / "activation-marker").exists() for path in (root, sibling))


@pytest.mark.platforms("linux", "macos")
def test_parent_step_cannot_skip_a_missing_directory(backend):
    _client, root, secondary, token = backend
    assert host_rendezvous.publish_record(
        host_rendezvous.ROLE_SERVE, host="127.0.0.1", port=9231, token=token)
    selected = secondary.parent / "missing" / ".." / secondary.name
    result = plugins_activation.notify_serve_backend("activation-probe", selected)
    assert result and result["ok"] is False
    assert not (secondary / "activation-marker").exists()
    assert not (root / "activation-marker").exists()
