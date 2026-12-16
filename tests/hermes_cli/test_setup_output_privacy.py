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
