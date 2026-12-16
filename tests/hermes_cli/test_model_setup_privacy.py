"""Model and platform setup can confirm changes without echoing private inputs."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize("source, label", [
    ("bitwarden", "Bitwarden"),
    ("1password", "1Password"),
    ("private-fixture-alias", "external secret source"),
])
def test_existing_key_displays_only_known_sources(monkeypatch, capsys, source, label):
    from hermes_cli.main_provider_setup import _prompt_api_key

    monkeypatch.setattr("hermes_cli.env_loader.get_secret_source", lambda _: source)
    monkeypatch.setattr("builtins.input", lambda _: "k")
    profile = SimpleNamespace(api_key_env_vars=["PRIVATE_FIXTURE_ENV"], name="Private fixture")
    assert _prompt_api_key(profile, "fixture-value") == ("fixture-value", False)
    out = capsys.readouterr().out
    assert "configured" in out and label in out
    assert "fixture" not in out.lower()


def test_platform_allowlist_confirmations_hide_phone_numbers(monkeypatch, capsys):
    from hermes_cli import main_platform_setup as setup

    monkeypatch.setattr(setup, "_yes_no", lambda _: True)
    monkeypatch.setattr(setup, "line_input", lambda _: "555 0102")
    save = Mock()
    setup._whatsapp_allowed_users("bot", lambda _: "5550101", save)
    save.assert_called_once_with("WHATSAPP_ALLOWED_USERS", "5550102")
    out = capsys.readouterr().out
    assert "configured" in out and "555" not in out
    setup._report_whatsapp_allowlist("*")
    assert "anyone" in capsys.readouterr().out


def test_catalog_candidates_keep_credential_descriptors_out_of_picker(monkeypatch):
    from hermes_cli import model_switch_providers as providers

    profile = SimpleNamespace(auth_type="api_key", name="private", api_key_env_vars=["PRIVATE_FIXTURE_ENV"])
    monkeypatch.setattr("hermes_cli.auth.PROVIDER_REGISTRY", {"fixture": profile})
    monkeypatch.setattr("agent.models_dev.models_dev_provider_map", lambda: {"fixture": "example"})
    monkeypatch.setattr("hermes_cli.auth.is_runtime_provider_routable", lambda _: True)
    read = Mock(return_value="fixture-value")
    monkeypatch.setattr("hermes_cli.model_switch._scoped_key_env", read)
    pool = Mock(return_value=False)
    monkeypatch.setattr(providers, "_raw_pool_usable", pool)

    def candidates():
        return list(providers._iter_builtin_candidates({"example": {}}, set(), set(), for_picker=True))

    assert candidates() == [("fixture", "example")]
    read.assert_called_once_with("PRIVATE_FIXTURE_ENV")
    pool.assert_not_called()
    read.return_value = ""
    assert candidates() == []
    pool.assert_called_once_with("fixture", for_picker=True)


def test_auxiliary_endpoint_keeps_credentials_out_of_confirmation(monkeypatch, capsys):
    from hermes_cli import main_provider_setup as setup

    url = "https://example.test/fixture-path"
    answers = iter([url, "fixture-model", "fixture-key"])
    save = Mock()
    monkeypatch.setattr(setup, "_ask", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(setup, "_save_aux_choice", save)
    monkeypatch.setattr(setup, "_aux_task_takes_reasoning", lambda _: False)
    setup._aux_flow_custom_endpoint("vision", {})
    save.assert_called_once_with("vision", provider="custom", model="fixture-model", base_url=url,
                                 api_key="fixture-key", reasoning_effort=None)
    out = capsys.readouterr().out
    assert "custom endpoint saved" in out and "fixture" not in out


def test_vertex_confirmation_omits_credential_path(monkeypatch, capsys):
    from hermes_cli import model_setup_flows as flows

    monkeypatch.setattr("hermes_cli.config.get_env_value", lambda _: "fixture-account.json")
    monkeypatch.setattr("hermes_cli.config.load_config", lambda: {})
    monkeypatch.setattr(flows, "_ask", lambda *args, **kwargs: None)
    flows._model_flow_vertex({})
    out = capsys.readouterr().out
    assert "service account JSON configured" in out and "fixture-account.json" not in out


def test_provider_hooks_log_only_the_failed_operation(monkeypatch, caplog):
    from hermes_cli import models, model_normalize

    profile = SimpleNamespace(
        auth_type="external_process", fallback_models=["example"],
        fetch_models=Mock(side_effect=RuntimeError("fixture-details")),
        normalize_model_id=Mock(side_effect=RuntimeError("fixture-details")),
    )
    monkeypatch.setattr("providers.get_provider_profile", lambda _: profile)
    caplog.set_level("DEBUG", logger="hermes_cli.models")
    caplog.set_level("DEBUG", logger="hermes_cli.model_normalize")
    assert model_normalize.normalize_model_for_provider("example", "fixture-provider") == "example"
    assert models._profile_live_catalog("fixture-provider") == ["example"]
    assert "Model ID normalization failed" in caplog.messages
    assert "External process model catalog fetch failed" in caplog.messages
    assert "fixture-provider" not in caplog.text and "fixture-details" not in caplog.text


def test_saved_endpoint_menu_hides_path_and_query():
    from hermes_cli.main_provider_setup import _format_aux_current

    label = _format_aux_current({"base_url": "https://example.test:8080/private-route?key=fixture"})
    assert label == "custom (example.test:8080)"


def test_kimi_manual_model_name_is_saved_without_echo(monkeypatch, capsys):
    from hermes_cli import model_setup_flows as flows, model_setup_flows_common as common, models

    monkeypatch.setattr(flows, "_ensure_flow_api_key", lambda *_: ("", "fixture-key", False))
    monkeypatch.setattr("hermes_cli.config.get_env_value", lambda _: "")
    monkeypatch.setitem(models._PROVIDER_MODELS, "moonshot", [])
    monkeypatch.setattr(common, "line_input", lambda _: "fixture-deployment")
    persist = Mock()
    monkeypatch.setattr(common, "_persist_model", persist)
    flows._model_flow_kimi({})
    assert persist.call_args.args == ("fixture-deployment", "kimi-coding")
    out = capsys.readouterr().out
    assert "Default model saved for Moonshot" in out and "fixture" not in out


def test_azure_configuration_persists_inputs_without_echoing_them(monkeypatch, capsys):
    from hermes_cli import model_setup_flows_azure as azure

    endpoint = "https://example.test/fixture-path"
    answers = iter([endpoint, "1", "fixture-key", "fixture-deployment"])
    monkeypatch.setattr(azure, "_ask", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(azure, "_azure_detect_transport", lambda *_: ("chat_completions", []))
    monkeypatch.setattr("hermes_cli.azure_detect.lookup_context_length", lambda *args, **kwargs: 123456)
    monkeypatch.setattr("hermes_cli.config.get_env_value", lambda _: "")
    save_key = Mock()
    monkeypatch.setattr("hermes_cli.config.save_env_value", save_key)
    model = {}
    monkeypatch.setattr(azure, "_load_config_model_section", lambda: ({"model": model}, model))
    commit = Mock()
    monkeypatch.setattr(azure, "_commit_model_config", commit)
    config = {}
    azure._model_flow_azure_foundry(config)
    save_key.assert_called_once_with("AZURE_FOUNDRY_API_KEY", "fixture-key")
    commit.assert_called_once_with(config)
    assert model["base_url"] == endpoint and model["default"] == "fixture-deployment"
    assert model["context_length"] == 123456
    out = capsys.readouterr().out
    assert "OpenAI-style" in out and "Context length: auto-detected" in out
    assert "fixture" not in out and "123,456" not in out


def test_azure_probe_failure_omits_endpoint_and_error_details(monkeypatch, caplog):
    from hermes_cli import azure_detect

    monkeypatch.setattr(azure_detect, "open_credentialed_url", Mock(side_effect=OSError("fixture-info")))
    caplog.set_level("DEBUG", logger=azure_detect.__name__)
    assert azure_detect._http_get_json("https://example.test/fixture-path", "fixture-key") == (0, None)
    assert "Azure model discovery request failed" in caplog.messages
    assert "fixture" not in caplog.text
