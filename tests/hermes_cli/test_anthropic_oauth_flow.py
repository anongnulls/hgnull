"""API key setup keeps native Claude Code authentication separate."""

from unittest.mock import Mock

import pytest

from hermes_cli import model_setup_flows


@pytest.mark.parametrize("value", ["", None, "cc-external", "sk-ant-oat-test"])
def test_direct_api_setup_does_not_save_a_native_login(monkeypatch, value):
    save = Mock()
    monkeypatch.setattr(model_setup_flows, "_ask", lambda *a, **kw: value)
    monkeypatch.setattr("hermes_cli.config.save_anthropic_api_key", save)
    assert model_setup_flows._anthropic_authenticate() is False
    save.assert_not_called()


def test_explicit_api_key_is_saved_by_the_api_provider(monkeypatch, capsys):
    save = Mock()
    monkeypatch.setattr(model_setup_flows, "_ask", lambda *a, **kw: "fixture-api-key")
    monkeypatch.setattr("hermes_cli.config.save_anthropic_api_key", save)
    assert model_setup_flows._anthropic_authenticate() is True
    assert save.call_args.args == ("fixture-api-key",)
    assert "fixture-api-key" not in capsys.readouterr().out
