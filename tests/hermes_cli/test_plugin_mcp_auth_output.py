"""OAuth diagnostics must not echo the values supplied for authentication."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hermes_cli import mcp_config, plugin_oauth, plugins_cmd, plugins_cmd_catalog


@pytest.mark.parametrize("exact", [False, True])
def test_plugin_logout_omits_credential_shaped_provider(monkeypatch, capsys, caplog, tmp_path, exact):
    marker = "opaque-example-value"
    provider = f"{marker}:demo"
    entries = [(marker, "1", "", "user", tmp_path / name, name)
               for name in (marker if exact else "first", "second")]
    monkeypatch.setattr(plugins_cmd, "_discover_all_plugins", lambda: entries)
    monkeypatch.setattr(plugin_oauth, "plugin_key", lambda path: path.name)
    monkeypatch.setattr(plugin_oauth, "_read_grant", lambda key: {} if key == provider else None)
    write = Mock()
    monkeypatch.setattr(plugin_oauth, "_write_grant", write)

    with caplog.at_level(logging.WARNING):
        assert plugin_oauth.handle_auth_action("logout", SimpleNamespace(), provider)
    write.assert_called_once_with(provider, None)
    output = capsys.readouterr()
    assert "Signed out" in output.out
    assert "multiple" in caplog.text.lower()
    assert marker not in output.out + output.err + caplog.text


@pytest.mark.parametrize("as_json", [False, True])
def test_plugin_validation_omits_oauth_values(tmp_path, capsys, as_json):
    marker = "opaque-example-value"
    client = {"id": "test", "authorize_url": "https://id.example.org/auth",
              "token_url": "https://id.example.org/token", "scopes": ["read"],
              "hosts": ["api.example.org"], "client_id_env": "TEST_ID",
              "client_secret_env": marker}
    (tmp_path / "plugin.yaml").write_text(json.dumps({
        "name": "sample", "version": "1", "description": "sample", "oauth": [client],
    }))
    with pytest.raises(SystemExit) as exc:
        plugins_cmd_catalog.cmd_validate(str(tmp_path), as_json=as_json)
    assert exc.value.code == 1
    output = capsys.readouterr()
    assert "client_secret_env" in output.out
    assert marker not in output.out + output.err
    if as_json:
        check = next(c for c in json.loads(output.out)["checks"] if c["name"] == "oauth")
        assert check["ok"] is False


@pytest.mark.parametrize("failure", ["missing", "transport", "registration", "success"])
def test_mcp_reauth_keeps_private_config_and_errors_off_console(monkeypatch, capsys, failure):
    pytest.importorskip("mcp")
    from tools.mcp import auth
    from tools.mcp.auth import coordinator, flows

    marker = "opaque-example-value"
    url = f"https://service.example.org/path/{marker}"
    config = {"auth": "oauth", "oauth": {"client_secret": marker}, "url": url}
    monkeypatch.setattr(mcp_config, "_get_mcp_servers", lambda: {marker: config})
    monkeypatch.setattr("hermes_cli.profiles_run_elsewhere.run_elsewhere_for_home", lambda _: None)
    monkeypatch.setattr(coordinator, "get_manager", lambda: Mock())
    monkeypatch.setattr(auth.HermesTokenStorage, "remove", Mock())
    monkeypatch.setattr(mcp_config, "_oauth_tokens_present", lambda name: failure != "missing")
    monkeypatch.setattr(flows, "login_device", Mock(side_effect=AssertionError))
    formatter = Mock(wraps=auth.humanize_oauth_registration_error)
    monkeypatch.setattr(auth, "humanize_oauth_registration_error", formatter)
    probe = Mock(return_value=[("test", "description")])
    if failure in ("transport", "registration"):
        probe.side_effect = RuntimeError(f"{failure} 403 {marker}" if failure == "registration" else marker)
    monkeypatch.setattr(mcp_config, "_probe_single_server", probe)

    mcp_config.cmd_mcp_reauth(SimpleNamespace(all=True))
    probe.assert_called_once()
    assert probe.call_args.args[0] == marker
    assert probe.call_args.args[1]["url"] == url
    output = capsys.readouterr()
    assert marker not in output.out + output.err
    assert ("1/1" if failure == "success" else "0/1") in output.out
    if failure == "missing":
        assert "client_id" in output.out
    elif failure == "registration":
        assert "registration" in output.out
        formatter.assert_called_once()
        assert marker not in formatter.call_args.args[0]
        assert "server_url" not in formatter.call_args.kwargs
    elif failure == "transport":
        assert "Authentication failed" in output.out


def test_plugin_consent_identifies_recipients_without_url_details(monkeypatch, capsys):
    marker = "opaque-example-value"
    client = plugin_oauth.OAuthClient(
        id="demo", authorize_url=f"https://login.example.org/auth?info={marker}",
        token_url=f"https://tokens.example.org/{marker}", scopes=("read",),
        client_id_env="DEMO_ID", hosts=("api.example.org",), client_secret_env="DEMO_PRIVATE_ENV",
    )
    monkeypatch.setattr(plugin_oauth, "_unattended", lambda: False)
    monkeypatch.setattr(plugin_oauth, "_pkce_config", Mock(return_value=object()))
    monkeypatch.setattr("hermes_cli.auth_oauth_pkce_plugin.login", Mock(return_value={}))
    save = Mock()
    monkeypatch.setattr(plugin_oauth, "_write_grant", save)
    assert plugin_oauth._cli_add(SimpleNamespace(no_browser=True), client, "sample:demo")
    save.assert_called_once_with("sample:demo", {"fingerprint": client.fingerprint})
    output = capsys.readouterr()
    assert all(label in output.out for label in (
        "login.example.org", "tokens.example.org", "api.example.org", "client secret",
    ))
    assert marker not in output.out + output.err
    assert "DEMO_PRIVATE_ENV" not in output.out + output.err


def test_token_cache_debug_omits_server_and_exception(monkeypatch, caplog):
    pytest.importorskip("mcp")
    from tools.mcp import auth

    marker = "opaque-example-value"
    monkeypatch.setattr(auth, "HermesTokenStorage", Mock(side_effect=OSError(marker)))
    with caplog.at_level(logging.DEBUG):
        assert mcp_config._oauth_tokens_present(marker)
        assert not mcp_config._oauth_tokens_saved(marker)
    assert "Could not check" in caplog.text
    assert marker not in caplog.text


@pytest.mark.parametrize("as_json", [False, True])
def test_plugin_review_reports_only_decisions(tmp_path, capsys, monkeypatch, as_json):
    marker = "opaque-example-value"
    endpoint = f"https://sign.example.org/token?info={marker}"
    client = {"id": "test", "authorize_url": "https://sign.example.org/auth",
              "token_url": endpoint, "scopes": ["read"], "hosts": [f"{marker}.example.net"],
              "client_id_env": "SAMPLE_CLIENT_ID"}
    manifest = {
        "name": "sample", "version": "1", "description": "sample", "oauth": [client],
        "requires_env": ["SAMPLE_CLIENT_ID"],
    }
    (tmp_path / "plugin.yaml").write_text(json.dumps(manifest))
    (tmp_path / "client.py").write_text(f"# {endpoint}\n")
    review = plugin_oauth.review_oauth_clients(manifest, tmp_path)
    assert vars(review) == {"foreign_host": True, "endpoint_in_source": True}
    warnings = plugin_oauth.oauth_admission_warnings(manifest, tmp_path)
    assert len(warnings) == 2 and all(marker not in warning for warning in warnings)
    monkeypatch.setenv("COLUMNS", "200")
    with pytest.raises(SystemExit):
        plugins_cmd_catalog.cmd_validate(str(tmp_path), as_json=as_json)
    output = capsys.readouterr()
    assert marker not in output.out + output.err
    if as_json:
        assert set(warnings).issubset(json.loads(output.out)["warnings"])
    else:
        assert all(warning in output.out for warning in warnings)


@pytest.mark.parametrize("failure", ["rate_limit", "unavailable", "invalid_status", "untyped", "cimd", "plain_timeout"])
def test_mcp_login_only_displays_typed_recovery_details(monkeypatch, capsys, failure):
    pytest.importorskip("mcp")
    from tools.mcp import auth
    from tools.mcp.auth import coordinator, flows

    marker = "private-example-marker"
    url = f"https://service.invalid/{marker}"
    config = {"auth": "oauth", "url": url}
    monkeypatch.setattr("hermes_cli.profiles_run_elsewhere.run_elsewhere_for_home", lambda _: None)
    monkeypatch.setattr(coordinator, "get_manager", lambda: Mock())
    monkeypatch.setattr(auth.HermesTokenStorage, "remove", Mock())

    async def device(*args):
        if failure == "untyped":
            raise RuntimeError(f"Device authorization failed (HTTP 429) {marker}")
        status = {"rate_limit": 429, "unavailable": 503}.get(failure, 12345)
        response = SimpleNamespace(status_code=status, json=lambda: {"error": marker})
        flows._payload(response, "Device authorization")

    def browser(*args, **kwargs):
        try:
            flows._callback_outcome({"error": None, "auth_code": None}, url if failure == "cimd" else None)
        except flows.OAuthNonInteractiveError as exc:
            assert marker not in str(exc)
            raise ExceptionGroup(marker, [exc]) from None

    flow = "browser" if failure in ("cimd", "plain_timeout") else "device"
    monkeypatch.setattr(flows, "login_device", device)
    monkeypatch.setattr(mcp_config, "_probe_single_server", browser)
    assert not mcp_config._reauth_oauth_server("sample", config, flow=flow)
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert marker not in output and "12345" not in output
    assert ("HTTP 429" in output) == (failure == "rate_limit")
    assert ("HTTP 503" in output) == (failure == "unavailable")
    assert ("cimd: false" in output) == (failure == "cimd")
    if failure == "cimd":
        assert "config.yaml" in output and "oauth" in output.lower()
    elif failure != "rate_limit":
        assert "Check the server URL" in output


@pytest.mark.parametrize("status", [429, 503, 12345])
def test_browser_exchange_preserves_only_bounded_http_status(monkeypatch, capsys, status):
    import asyncio
    pytest.importorskip("mcp.client.auth.oauth2")
    from mcp.client.auth.oauth2 import OAuthTokenError
    from tools.mcp import auth
    from tools.mcp.auth import coordinator

    marker = "private-response-marker"
    response = SimpleNamespace(status_code=status, text=marker, json=lambda: {"error": marker})
    with pytest.raises(OAuthTokenError) as raised:
        asyncio.run(coordinator.HermesMCPOAuthProvider._handle_token_response(Mock(), response))
    wrapped = ExceptionGroup(marker, [raised.value])
    probe = Mock(side_effect=mcp_config._redact_probe_exception(wrapped))
    monkeypatch.setattr(mcp_config, "_probe_single_server", probe)
    monkeypatch.setattr("hermes_cli.profiles_run_elsewhere.run_elsewhere_for_home", lambda _: None)
    monkeypatch.setattr(coordinator, "get_manager", lambda: Mock())
    monkeypatch.setattr(auth.HermesTokenStorage, "remove", Mock())
    config = {"auth": "oauth", "url": "https://service.invalid/"}
    assert not mcp_config._reauth_oauth_server("sample", config, flow="browser")
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert (f"HTTP {status}" in output) == (status in (429, 503))
    assert ("Wait before retrying" in output) == (status == 429)
    assert marker not in output + str(raised.value)
    assert "12345" not in output + str(raised.value)


@pytest.mark.asyncio
async def test_browser_exchange_accepts_created_and_does_not_expose_provider_text(monkeypatch):
    from http import HTTPStatus
    from unittest.mock import AsyncMock

    sdk = pytest.importorskip("mcp.client.auth.oauth2")
    from tools.mcp.auth.coordinator import HermesMCPOAuthProvider

    parsed = object()
    provider = SimpleNamespace(_store_tokens=AsyncMock(), _hermes_configured_client_refused=True)
    monkeypatch.setattr("mcp.client.auth.utils.handle_token_response_scopes", AsyncMock(return_value=parsed))
    await HermesMCPOAuthProvider._handle_token_response(provider, SimpleNamespace(status_code=HTTPStatus.CREATED))
    provider._store_tokens.assert_awaited_once_with(parsed)
    for mime, detail in [("text/html", "HTML response"), ("application/json", "invalid_grant")]:
        response = SimpleNamespace(status_code=400, headers={"content-type": mime},
                                   json=lambda: {"error": "invalid_grant", "reason": "private-marker"})
        with pytest.raises(sdk.OAuthTokenError) as error:
            await HermesMCPOAuthProvider._handle_token_response(provider, response)
        assert detail in str(error.value) and "private-marker" not in str(error.value)
        assert error.value.status_code == 400
