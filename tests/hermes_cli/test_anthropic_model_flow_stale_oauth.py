"""A stale subscription token cannot silently qualify the API-key provider."""

from unittest.mock import Mock

from hermes_cli import model_setup_flows


def test_stale_token_requires_an_api_key_before_model_selection(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_TOKEN", "sk-ant-oat-test")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    prompt = Mock(return_value=False)
    select = Mock()
    monkeypatch.setattr(model_setup_flows, "_anthropic_authenticate", prompt)
    monkeypatch.setattr(model_setup_flows, "_pick_model_or_prompt", select)
    model_setup_flows._model_flow_anthropic({})
    prompt.assert_called_once()
    select.assert_not_called()
