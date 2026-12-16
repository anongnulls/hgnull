"""Config and prompt diagnostics must not echo any part of an opaque credential."""
import json

import pytest

from hermes_cli import config, dashboard_password, secret_prompt


@pytest.mark.parametrize("raw", [True, False])
@pytest.mark.parametrize("key", [
    "model.api_key", "DUMMY_API_KEY", "model", "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON",
    "TEAMS_INCOMING_WEBHOOK_URL", "A2A_PEER_TOKENS",
])
def test_get_credential_is_never_an_export(monkeypatch, capsys, key, raw):
    value = "opaque-fixture-credential"
    monkeypatch.setattr(config, "get_env_value", lambda name: value)
    monkeypatch.setattr(config, "load_config", lambda: {"model": {"api_key": value, "other": 12}})
    monkeypatch.setattr("agent.redact._redact_enabled", lambda: False)
    config.get_config_value(key, raw=raw, as_json=True)
    visible = json.loads(capsys.readouterr().out)
    assert visible == ({"api_key": "[redacted]", "other": 12} if key == "model" else "[redacted]")


def test_secret_prompt_never_repeats_prompt_or_mask_data(monkeypatch):
    monkeypatch.setattr(secret_prompt, "_stream_is_tty", lambda stream: True)

    def prompt(label, *, mask):
        assert label == "API key: " and mask == "*"
        return "sample"

    monkeypatch.setattr(secret_prompt, "_masked_secret_prompt_posix", prompt)
    monkeypatch.setattr(secret_prompt, "_masked_secret_prompt_windows", prompt)
    monkeypatch.setattr(secret_prompt.getpass, "getpass", lambda label: pytest.fail("unexpected fallback"))
    assert secret_prompt.masked_secret_prompt("API key [opaque input]: ", mask="opaque") == "sample"


def test_managed_username_is_not_disclosed(monkeypatch, tmp_path):
    from hermes_cli import managed_scope
    monkeypatch.setattr(managed_scope, "managed_config_keys", lambda: {"dashboard.basic_auth.username"})
    monkeypatch.setattr(managed_scope, "get_managed_dir", lambda: tmp_path)
    monkeypatch.setattr(managed_scope, "load_managed_config", lambda: {
        "dashboard": {"basic_auth": {"username": "opaque-input"}}})
    reason = dashboard_password._managed_config_refusal("different")
    assert "leave out --username" in reason and "opaque" not in reason
    assert dashboard_password._managed_config_refusal("opaque-input") is None


def test_config_diagnostics_omit_path_and_parser_input(tmp_path, caplog, capsys):
    from hermes_cli.config_read_errors import _warn_config_parse_failure
    _warn_config_parse_failure(tmp_path / "opaque-directory" / "config.yaml", ValueError("opaque-input"))
    err = capsys.readouterr().err
    assert "config edit" in err and "ValueError" in err
    assert "opaque" not in err + caplog.text


@pytest.mark.parametrize(("key", "value", "expected"), [
    ("UNLISTED_PLUGIN_FLAG", "opaque-input", "[redacted]"),
    ("TELEGRAM_GROUP_ALLOWED_USERS", "111,222", "[redacted]"),
    ("HGNULL_TIMEZONE", "UTC", "UTC"),
    ("HGNULL_TIMEZONE", "opaque-input", "[redacted]"),
    ("TERMINAL_ENV", "ssh", "ssh"),
    ("TERMINAL_ENV", "opaque-input", "[redacted]"),
    ("DISCORD_REPLY_TO_MODE", "first", "first"),
    ("API_SERVER_ENABLED", "true", "true"),
    ("API_SERVER_ENABLED", "opaque-input", "[redacted]"),
])
def test_config_env_emits_only_known_public_choices(key, value, expected, monkeypatch, capsys):
    monkeypatch.setattr(config, "get_env_value", lambda name: value)
    config.get_config_value(key, raw=True, as_json=True)
    assert json.loads(capsys.readouterr().out) == expected


def test_collector_restricts_terminal_output_to_prompt_labels_and_masks():
    parts = []
    chars = iter("sample\r")
    result = secret_prompt._collect_masked_input(
        lambda: next(chars), parts.append, "API key [opaque input]: ", mask="opaque")
    assert result == "sample"
    assert "".join(parts) == "API key: ******\r\n"
