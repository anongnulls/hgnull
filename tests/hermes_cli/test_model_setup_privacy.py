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
