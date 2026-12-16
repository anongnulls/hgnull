"""Public CLI recovery instructions without reflected credentials or private labels."""

import io
import sys
import urllib.error
from unittest.mock import Mock

import pytest

_PRIVATE = "fixture-private-marker"


@pytest.mark.parametrize("interactive", [False, True])
def test_codex_only_polls_after_a_terminal_receives_the_prompt(monkeypatch, interactive):
    from hermes_cli import auth_codex
    from hermes_cli.auth_constants import AuthError

    output, errors = io.StringIO(), io.StringIO()
    monkeypatch.setattr(errors, "isatty", lambda: interactive)
    monkeypatch.setattr(sys, "stderr", errors)
    monkeypatch.setattr(sys, "stdout", output)
    request = {"device_auth_id": "demo", "user_code": "DEMO-PAIR", "interval": 1}
    monkeypatch.setattr(auth_codex, "_codex_request_device_code", lambda *args: request)
    poll = Mock(return_value={})
    exchange = Mock(return_value={})
    monkeypatch.setattr(auth_codex, "_codex_poll_authorization_code", poll)
    monkeypatch.setattr(auth_codex, "_codex_exchange_authorization_code", exchange)
    if interactive:
        auth_codex._codex_device_code_login()
        poll.assert_called_once()
        exchange.assert_called_once()
        assert "DEMO-PAIR" in errors.getvalue()
    else:
        with pytest.raises(AuthError, match="interactive terminal"):
            auth_codex._codex_device_code_login()
        poll.assert_not_called()
        exchange.assert_not_called()
        assert "terminal" in output.getvalue() and "Waiting" not in output.getvalue()
        assert "DEMO-PAIR" not in errors.getvalue()
    assert "DEMO-PAIR" not in output.getvalue() and "auth.openai.com" not in output.getvalue()


@pytest.mark.parametrize("raw", [False, True])
def test_secret_yaml_fallback_preserves_presence_and_migration_guidance(monkeypatch, capsys, raw):
    from hermes_cli import config

    key = "IRC_NICKSERV_PASSWORD"
    monkeypatch.setattr(config, "get_env_value", lambda _: None)
    monkeypatch.setattr(config, "read_raw_config_readonly", lambda: {key: _PRIVATE})
    config.get_config_value(key, raw=raw)
    out, err = capsys.readouterr()
    assert "[redacted]" in out and "stale top-level config.yaml" in err
    assert _PRIVATE not in out + err
    monkeypatch.setattr(config, "get_env_value", lambda _: _PRIVATE)
    config.get_config_value(key, raw=raw)
    out, err = capsys.readouterr()
    assert "[redacted]" in out and "stale" not in err
    assert _PRIVATE not in out + err


def test_qwen_status_explains_the_disabled_flow(capsys):
    from hermes_cli import status_auth

    status_auth._render_oauth_blocks({"qwen": {"logged_in": False, "error": _PRIVATE}})
    out = capsys.readouterr().out
    assert "Qwen OAuth is disabled" in out and "API-key provider" in out and "hgnull model" in out
    assert "Sign in again" not in out and _PRIVATE not in out


@pytest.mark.parametrize("code", [429, 500])
def test_enrollment_preserves_status_without_connector_details(monkeypatch, code):
    from hermes_cli import gateway_enroll

    body = io.BytesIO(_PRIVATE.encode())
    failure = urllib.error.HTTPError("https://connector.invalid", code, _PRIVATE, {}, body)
    monkeypatch.setattr(gateway_enroll, "open_tls_or_loopback_url", Mock(side_effect=failure))
    with pytest.raises(gateway_enroll._EnrollmentError) as err:
        gateway_enroll._post_enroll(connector_base_url="https://connector.invalid", access_token=_PRIVATE,
                                    enrollment_token=_PRIVATE, gateway_id="test")
    assert str(code) in str(err.value)
    assert _PRIVATE not in str(err.value) and body.closed


@pytest.mark.parametrize("users", ['["*"]', '["fixture-private-marker", "*"]', "fixture-private-marker, *"])
def test_whatsapp_unrestricted_list_warning_uses_adapter_rules(capsys, users):
    from hermes_cli.main_platform_setup import _report_whatsapp_allowlist

    _report_whatsapp_allowlist(users)
    out = capsys.readouterr().out
    assert "anyone" in out and _PRIVATE not in out


def test_status_labels_never_use_plugin_metadata(monkeypatch):
    from hermes_cli import models_catalog_static as catalog, status

    monkeypatch.setattr(status, "resolve_requested_provider", lambda: "auto")
    for slug, expected in (("example-plugin", "Custom endpoint"), ("anthropic", "Anthropic")):
        monkeypatch.setitem(catalog._PROVIDER_LABELS, slug, _PRIVATE)
        monkeypatch.setattr(status, "resolve_provider", lambda _, slug=slug: slug)
        label = status._effective_provider_label()
        assert expected in label and _PRIVATE not in label


@pytest.mark.parametrize("missing", [False, True])
def test_direct_agent_setup_guidance_only_for_missing_provider(monkeypatch, capsys, missing):
    import run_agent
    from agent.auxiliary_unavailable import ProviderNotConfiguredError

    monkeypatch.setattr("agent.ssl_verify.install_truststore", lambda: None)
    failure = ProviderNotConfiguredError if missing else RuntimeError
    monkeypatch.setattr(run_agent, "AIAgent", Mock(side_effect=failure(_PRIVATE)))
    run_agent.main()
    out, err = capsys.readouterr()
    assert _PRIVATE not in out + err
    assert ("hgnull model" in out and "hgnull setup" in out) == missing


@pytest.mark.parametrize("opened", [True, False])
def test_device_prompt_reports_browser_delivery_without_using_redirected_streams(monkeypatch, capsys, opened):
    from hermes_cli import auth_device_flow

    launch = Mock(return_value=opened)
    monkeypatch.setattr(auth_device_flow.webbrowser, "open", launch)
    link = "https://example.invalid/connect?code=DEMO-PAIR"
    delivered = auth_device_flow._print_device_code_instructions(link, "DEMO-PAIR", open_browser=True)
    launch.assert_called_once_with(link)
    assert delivered is opened
    out, err = capsys.readouterr()
    assert "DEMO-PAIR" not in out + err and link not in out + err
