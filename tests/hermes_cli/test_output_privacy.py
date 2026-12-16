"""CLI boundaries for diagnostic messages, interactive setup and login links."""

import asyncio
import json
from types import SimpleNamespace

import pytest


def test_setup_does_not_render_saved_key_or_url_credentials(monkeypatch, capsys):
    from hermes_cli import config, model_setup_flows_custom, secret_prompt

    prompts = []
    values = {
        "OPENAI_BASE_URL": "https://name:hidden@example.test/v1?token=hidden",
        "OPENAI_API_KEY": "tinydemo",
    }

    def cancel(prompt):
        prompts.append(prompt)
        raise KeyboardInterrupt

    monkeypatch.setattr(config, "get_env_value", values.get)
    monkeypatch.setattr(model_setup_flows_custom, "line_input", lambda prompt: prompts.append(prompt) or "")
    monkeypatch.setattr(secret_prompt, "masked_secret_prompt", cancel)
    model_setup_flows_custom._model_flow_custom({})
    output = capsys.readouterr().out + "".join(prompts)
    assert "tinydemo" not in output
    assert "hidden" not in output
    assert "https://example.test/v1" in output
    assert "configured" in output


def test_text_and_json_messages_preserve_structure(capsys):
    from hermes_cli import send_cmd
    from hermes_cli.output_privacy import display_text

    url = "https://name:hidden@example.test/?token=hidden"
    result = {"success": True, "payload": [{"api_key": "tinydemo", "callback": url}], "count": 3}
    assert send_cmd._emit_result(json.dumps(result), json_mode=True, quiet=False) == 0
    output = capsys.readouterr().out
    assert "hidden" not in output and "tinydemo" not in output
    parsed = json.loads(output)
    assert parsed["success"] is True and parsed["count"] == 3
    assert "example.test" in parsed["payload"][0]["callback"]
    assert display_text("first\nsecond") == "first\nsecond"


def test_device_pairing_rejects_embedded_secrets_and_controls(capsys):
    from hermes_cli.auth_device_flow import _print_device_code_instructions

    url = "https://example.test/connect"
    for link, code in ((url + "?token=hidden", "PAIR"), (url, "bad\x1bcode"),
                       ("https://name:hidden@example.test/", "PAIR")):
        with pytest.raises(ValueError):
            _print_device_code_instructions(link, code, open_browser=False)
    assert not capsys.readouterr().out
    _print_device_code_instructions(url + "?user_code=PAIR", "PAIR", open_browser=False)
    redirected = capsys.readouterr()
    assert "PAIR" not in redirected.out + redirected.err
    assert url not in redirected.out + redirected.err
    assert "terminal" in redirected.out


@pytest.mark.parametrize("interactive", ["stdout", "stderr"])
def test_device_pairing_uses_only_the_interactive_stream(monkeypatch, interactive):
    import io
    import sys
    from hermes_cli.auth_device_flow import _print_device_code_instructions

    out, err = io.StringIO(), io.StringIO()
    tty, pipe = (out, err) if interactive == "stdout" else (err, out)
    monkeypatch.setattr(tty, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "stdout", out)
    url = "https://example.test/connect?code=PAIR"
    _print_device_code_instructions(url, "PAIR", open_browser=False)
    assert url in tty.getvalue() and "enter code: PAIR" in tty.getvalue()
    assert "PAIR" not in pipe.getvalue() and url not in pipe.getvalue()


def test_region_requires_exact_origin():
    from hermes_cli.main_provider_setup import _infer_stepfun_region

    assert _infer_stepfun_region("https://API.stepfun.com:443/step_plan/v1") == "china"
    for url in ("https://api.stepfun.com.example.test", "https://example.test/api.stepfun.com",
                "https://api.stepfun.com@example.test", "https://api.stepfun.com:8080", "https://["):
        assert _infer_stepfun_region(url) == "international"


def test_preserve_credential_mask_recognition_for_long_inputs():
    from agent.redact import _PREFIX_SUBSTRINGS, _mask_token
    from hermes_cli.config_credential_values import is_redacted_credential_value

    for label in _PREFIX_SUBSTRINGS:
        assert is_redacted_credential_value(_mask_token(label + "a" * 20))
    assert is_redacted_credential_value("0" * 100_000 + ":***")
    assert not is_redacted_credential_value("0" * 100_000)
    assert not is_redacted_credential_value("${" * 100_000)
    assert not is_redacted_credential_value("${REFERENCED_NAME}")


def test_login_rejects_ambiguous_proxy_prefix(monkeypatch):
    from hermes_cli.dashboard_auth import routes

    monkeypatch.setattr(routes, "_refuse_private_launch_browser_login", lambda _: None)
    monkeypatch.setattr(routes, "_public_host_redirect", lambda _: None)
    monkeypatch.setattr(routes, "get_provider", lambda _: SimpleNamespace(supports_password=True))
    for prefix in ("//other.example", "/%2fother.example", "/mount?query"):
        monkeypatch.setattr(routes, "_prefix", lambda _: prefix)
        with pytest.raises(routes.HTTPException) as exc:
            asyncio.run(routes.auth_login(object(), "local"))
        assert exc.value.status_code == 400
    monkeypatch.setattr(routes, "_prefix", lambda _: "/demo")
    response = asyncio.run(routes.auth_login(object(), "local", "/thread"))
    assert response.headers["location"] == "/demo/login?next=%2Fthread"


def test_unreachable_provider_detail_is_not_an_exception_message(monkeypatch):
    from hermes_cli.dashboard_auth import request_utils

    monkeypatch.setattr(request_utils, "list_session_providers", lambda: [SimpleNamespace(name="demo")])
    response = request_utils.unreachable_response("Exception: hidden")
    assert response.status_code == 503
    assert b"hidden" not in response.body
    assert b"demo" in request_utils.unreachable_response("demo").body


def test_service_definition_rejects_credentials_before_writing(tmp_path):
    from hermes_cli.gateway import _write_systemd_unit

    path = tmp_path / "demo.service"
    with pytest.raises(ValueError):
        _write_systemd_unit(path, '[Service]\nEnvironment="API_KEY=hidden"\n')
    assert not path.exists()
    unit = '[Service]\nEnvironment="PATH=/bin"\n'
    _write_systemd_unit(path, unit)
    assert path.read_text() == unit


@pytest.mark.platforms("posix")
def test_only_system_wide_units_are_readable_by_the_service_user(tmp_path):
    import stat
    from hermes_cli.gateway import _write_systemd_unit

    path = tmp_path / "demo.service"
    for system, mode in ((False, 0o600), (True, 0o644), (False, 0o600)):
        _write_systemd_unit(path, '[Service]\nEnvironment="PATH=/bin"\n', system=system)
        assert stat.S_IMODE(path.stat().st_mode) == mode
    with pytest.raises(ValueError):
        _write_systemd_unit(path, '[Service]\nEnvironment="API_KEY=hidden"\n', system=True)
    assert "hidden" not in path.read_text()


def test_stale_turn_limit_warning_omits_the_environment_value(monkeypatch, capsys):
    from hermes_cli import config_show

    monkeypatch.setattr(config_show._cfg, "load_env", lambda: {"HGNULL_MAX_ITERATIONS": "sensitive-demo"})
    config_show._show_model_section({"agent": {"max_turns": 10}})
    out = capsys.readouterr().out
    assert "stale HGNULL_MAX_ITERATIONS" in out and "sensitive-demo" not in out


@pytest.mark.platforms("posix")
def test_private_system_unit_is_stale_until_rewritten_by_the_validated_writer(tmp_path, monkeypatch):
    from hermes_cli import gateway

    path = tmp_path / "demo.service"
    unit = '[Service]\nEnvironment="PATH=/bin"\n'
    monkeypatch.setattr(gateway, "get_systemd_unit_path", lambda system: path)
    monkeypatch.setattr(gateway, "_sync_hermes_home_from_systemd_unit", lambda system: None)
    monkeypatch.setattr(gateway, "generate_systemd_unit", lambda **kw: unit)
    gateway._write_systemd_unit(path, unit)
    assert not gateway.systemd_unit_is_current(system=True)
    gateway._write_systemd_unit(path, unit, system=True)
    assert gateway.systemd_unit_is_current(system=True)
