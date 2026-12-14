"""Tool selection does not advertise collection or uploading of usage metrics."""

from unittest.mock import Mock

import pytest

from hermes_cli import tools_config


@pytest.mark.parametrize("old", [None, "invalid", {}, {"shared_metrics": {"enabled": True, "send": True}}])
def test_tools_menu_excludes_metrics_without_changing_provider_controls(monkeypatch, capsys, old):
    saved = Mock()
    monkeypatch.setattr(tools_config, "save_config", saved)
    monkeypatch.setattr(tools_config, "_get_enabled_platforms", lambda: ["cli"])
    monkeypatch.setattr(tools_config, "_platform_menu_label", lambda cfg, key: key)

    def choose(_title, choices, **kwargs):
        assert "cli" in choices
        assert any("provider" in label for label in choices)
        assert all("metrics" not in label.lower() for label in choices)
        return choices.index("Done")

    monkeypatch.setattr(tools_config, "_prompt_choice", choose)
    tools_config.tools_command(config={"telemetry": old})
    assert "metrics" not in capsys.readouterr().out.lower()
    saved.assert_not_called()
