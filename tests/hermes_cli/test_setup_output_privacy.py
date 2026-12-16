"""Protect arbitrary setup and plugin inputs in human and JSON output."""

import json
from unittest.mock import Mock

import pytest


def test_discord_allowlist_keeps_entries_private(monkeypatch, capsys):
    from hermes_cli import config
    from plugins.platforms.discord.onboarding import _prompt_allowlist

    save = Mock()
    monkeypatch.setattr(config, "get_env_value", lambda key: "private-name,<@123456789>")
    monkeypatch.setattr(config, "save_env_value", save)
    _prompt_allowlist(None, lambda question: "new-name", None)
    save.assert_called_once_with("DISCORD_ALLOWED_USERS", "private-name,123456789,new-name")
    out = capsys.readouterr()
    for value in ("private-name", "123456789", "new-name"):
        assert value not in out.out + out.err
    assert "Existing entries" in out.out


def test_xai_voice_selection_keeps_id_private(monkeypatch, capsys):
    from hermes_cli import setup_tts

    monkeypatch.setattr(setup_tts._setup, "get_env_value", lambda key: "demo-provider")
    monkeypatch.setattr(setup_tts._setup, "prompt", lambda question: " private-voice ")
    config = {}
    assert setup_tts._tts_xai_step(config) == "xai"
    assert config["tts"]["xai"]["voice_id"] == "private-voice"
    out = capsys.readouterr()
    assert "xAI voice" in out.out
    assert "private-voice" not in out.out + out.err


@pytest.mark.parametrize("core", [False, True])
def test_trusted_inbound_guidance_omits_recorded_name(monkeypatch, core):
    from hermes_cli.plugin_validate import ValidationReport, _check_trusted_inbound

    check = Mock(return_value=core)
    monkeypatch.setattr("gateway.platform_registry.core_ships_platform", check)
    report = ValidationReport()
    _check_trusted_inbound(report, {"trusted_inbound": ["private-platform"]})
    check.assert_called_once_with("private-platform")
    assert report.ok is not core
    assert "private-platform" not in json.dumps(report.to_dict())
    detail = report.checks[0][2]
    assert "trusted_inbound" in detail
    assert ("core" if core else "allowlists and pairing") in detail


@pytest.mark.parametrize("reply, expected", [("", "fixture-default"), ("\x1b[200~new\x1b[201~", "new")])
def test_setup_never_displays_a_masked_default(monkeypatch, reply, expected):
    from hermes_cli import cli_output, setup

    private = Mock(return_value=reply)
    public = Mock(side_effect=AssertionError("secret reached public input"))
    monkeypatch.setattr(setup, "masked_secret_prompt", private)
    monkeypatch.setattr(cli_output, "line_input", public)
    assert setup.prompt("Private key", default="fixture-default", password=True) == expected
    assert "fixture-default" not in private.call_args.args[0]
    assert "Enter" in private.call_args.args[0]


@pytest.mark.parametrize("auto", [True, False])
def test_telegram_does_not_repeat_owner_or_allowlist(monkeypatch, capsys, auto):
    from types import SimpleNamespace
    from hermes_cli import cli_output, setup, setup_platforms

    owner = "349889992"
    saved, questions = {}, []
    result = SimpleNamespace(owner_user_id=owner) if auto else None
    monkeypatch.setattr(setup_platforms, "_obtain_telegram_token", lambda: ("fixture", result))
    monkeypatch.setattr(setup, "get_env_value", lambda key: "")
    monkeypatch.setattr(setup, "save_env_value", saved.__setitem__)
    monkeypatch.setattr(setup, "prompt_yes_no", lambda question, default: questions.append(question) or True)
    monkeypatch.setattr(cli_output, "line_input", lambda question: "extra-user" if auto else f"{owner},extra-user")
    monkeypatch.setattr(setup, "masked_secret_prompt", Mock(side_effect=AssertionError("unexpected hidden input")))
    setup_platforms._setup_telegram()
    assert saved["TELEGRAM_ALLOWED_USERS"] == f"{owner},extra-user"
    assert saved["TELEGRAM_HOME_CHANNEL"] == owner
    out = capsys.readouterr()
    assert "Telegram home channel" in out.out
    output = out.out + out.err + " ".join(questions)
    assert owner not in output and "extra-user" not in output


def test_a2a_existing_peer_tokens_stay_hidden_on_enter(monkeypatch, capsys):
    from hermes_cli import cli_output, setup
    from plugins.platforms import a2a

    public, private = Mock(return_value=""), Mock(return_value="")
    saved = {}
    peers = "demo:fixture-peer-value"
    monkeypatch.setattr(cli_output, "line_input", public)
    monkeypatch.setattr(setup, "masked_secret_prompt", private)
    monkeypatch.setattr(setup, "get_env_value", {"A2A_PEER_TOKENS": peers}.get)
    monkeypatch.setattr(setup, "save_env_value", saved.__setitem__)
    monkeypatch.setattr(setup, "prompt_yes_no", lambda *args: True)
    a2a.interactive_setup()
    out = capsys.readouterr()
    assert peers not in out.out + out.err
    assert all(peers not in call.args[0] for reader in (public, private) for call in reader.call_args_list)
    first, second = [call.args[0] for call in private.call_args_list]
    assert "Per-peer tokens" in first and "Shared bearer token" in second
    assert saved["A2A_PEER_TOKENS"] == peers


def test_slack_wizard_identifies_the_bot_and_app_tokens(monkeypatch, capsys):
    from hermes_cli import cli_output, config, secret_prompt, setup_platforms
    from plugins.platforms.slack import adapter

    saved = {}
    reader = Mock(side_effect=["fixture-bot", "fixture-app"])
    monkeypatch.setattr(secret_prompt, "_stream_is_tty", lambda _: False)
    monkeypatch.setattr(secret_prompt.getpass, "getpass", reader)
    monkeypatch.setattr(setup_platforms, "declines_reconfigure", lambda *args: False)
    monkeypatch.setattr(adapter, "_write_slack_manifest_and_instruct", lambda: None)
    monkeypatch.setattr(config, "save_env_value", saved.__setitem__)
    monkeypatch.setattr(config, "remove_env_value", lambda key: False)
    monkeypatch.setattr(cli_output, "line_input", lambda label: "")
    adapter.interactive_setup()
    assert saved == {"SLACK_BOT_TOKEN": "fixture-bot", "SLACK_APP_TOKEN": "fixture-app"}
    first, second = [call.args[0] for call in reader.call_args_list]
    assert "Slack bot token" in first and "Slack app token" in second
    out = capsys.readouterr()
    assert "fixture-" not in first + second + out.out + out.err
