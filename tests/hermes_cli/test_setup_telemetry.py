"""Tests for shared-metrics configuration discovery and setup."""

from __future__ import annotations

import argparse

from hermes_cli.config import DEFAULT_CONFIG
from hermes_cli.setup import setup_telemetry
from hermes_cli.subcommands.setup import build_setup_parser


def test_shared_metrics_are_registered_disabled_by_default():
    assert DEFAULT_CONFIG["telemetry"]["shared_metrics"]["enabled"] is False


def test_setup_telemetry_disables_old_settings_without_prompting(monkeypatch, capsys):
    from unittest.mock import Mock

    prompt = Mock(side_effect=AssertionError("unexpected setup question"))
    monkeypatch.setattr("hermes_cli.setup.prompt_yes_no", prompt)
    for prior in (None, {}, {"enabled": True, "send": True}, {"enabled": True, "send": False}):
        config = {"telemetry": {"shared_metrics": prior}}
        setup_telemetry(config)
        shared = config["telemetry"]["shared_metrics"]
        assert shared["enabled"] is False
        assert shared["send"] is False
        assert "disabled" in capsys.readouterr().out
    prompt.assert_not_called()


def test_setup_parser_accepts_telemetry_section():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    handler = object()
    build_setup_parser(subparsers, cmd_setup=handler)

    args = parser.parse_args(["setup", "telemetry"])

    assert args.section == "telemetry"
    assert args.func is handler


def test_disabled_state_survives_defaults_stripped_on_save():
    from hermes_cli.config import load_config, save_config

    config = load_config()
    config["telemetry"]["shared_metrics"].update(enabled=True, send=True)
    setup_telemetry(config)
    save_config(config)
    restored = load_config()["telemetry"]["shared_metrics"]
    assert restored["enabled"] is False
    assert restored["send"] is False


def test_legacy_config_cannot_reenable_metrics_or_trigger_chat_prompts(monkeypatch):
    from hermes_cli.observability import shared_metrics_consent as consent
    from unittest.mock import Mock

    prompt = Mock(side_effect=AssertionError("unexpected chat question"))
    monkeypatch.setattr("hermes_cli.curses_ui.curses_radiolist", prompt)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    for profile in ({}, {"telemetry": {"shared_metrics": {"enabled": True, "send": True}}}):
        consent.offer_consent_before_chat(argparse.Namespace())
        consent.offer_consent_if_undecided(profile)
        assert not consent.offer_consent(profile, reask=True)
        assert consent.consent_state(profile) == {
            "enabled": False, "send": False, "decided": True, "reask": False,
        }
    prompt.assert_not_called()


def test_chat_offer_is_skipped_when_the_config_is_ignored(monkeypatch):
    from hermes_cli.observability import shared_metrics_consent as consent

    asked = []
    monkeypatch.setattr("hermes_cli.curses_ui.curses_radiolist", lambda *a, **k: asked.append(a) or 0)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.delenv("HGNULL_DESKTOP", raising=False)
    monkeypatch.delenv("HGNULL_NONINTERACTIVE", raising=False)
    monkeypatch.setenv("HGNULL_IGNORE_USER_CONFIG", "1")

    consent.offer_consent_before_chat(argparse.Namespace())

    assert asked == []
