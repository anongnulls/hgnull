"""Diagnostic output must carry decisions, not arbitrary credential material."""

from types import SimpleNamespace

import pytest


_MARKER = "synthetic-private-diagnostic-marker"


def test_reconfigure_never_echoes_a_prefix(monkeypatch, capsys):
    from hermes_cli import tools_config_providers as tools

    monkeypatch.setattr(tools, "get_env_value", lambda key: _MARKER)
    monkeypatch.setattr(tools, "_prompt", lambda *args, **kwargs: "")
    assert tools._prompt_secret("EXAMPLE", "key", "", "", reconfigure=True, url_label="docs")
    output = capsys.readouterr().out
    assert "configured" in output and "Kept current" in output
    assert _MARKER[:8] not in output


def test_goal_loop_persists_only_verdict_and_turn_information(monkeypatch):
    from hermes_cli import goals

    events = []
    monkeypatch.setattr(goals, "judge_goal", lambda *args: ("continue", _MARKER, False, None, False))
    result = goals.run_kanban_goal_loop(
        task_id="example", goal_text="test", task_status_fn=lambda: "running",
        block_fn=lambda _: None, log=events.append,
        run_turn=lambda _: {"failed": True, "failure_reason": _MARKER},
    )
    assert result["outcome"] == "stopped"
    assert "verdict=continue" in events[0] and "worker failed" in events[1]
    assert _MARKER not in "".join(events)


def test_oauth_status_does_not_echo_arbitrary_metadata(capsys):
    from hermes_cli import status_auth

    status_auth._render_oauth_blocks({
        "codex": {"logged_in": False, "error": _MARKER, "auth_store": _MARKER},
        "qwen": {"expires_at_ms": _MARKER},
        "xai": {"logged_in": True, "last_refresh": _MARKER},
    })
    output = capsys.readouterr().out
    assert "Sign in again" in output and "(unknown)" in output
    assert _MARKER not in output


@pytest.mark.parametrize("as_json", [True, False])
def test_fallback_diagnostics_keep_verdict_without_runtime_fields(monkeypatch, capsys, as_json):
    from hermes_cli import fallback_check, runtime_provider

    monkeypatch.setattr(runtime_provider, "resolve_runtime_provider", lambda **kwargs: {
        "api_mode": _MARKER, "source": _MARKER, "api_key": "no-key-required",
        "base_url": f"http://127.0.0.1:8080/{_MARKER}?key={_MARKER}",
    })
    result = fallback_check.check_entry_static({"provider": "custom", "model": "demo"})
    assert result.ready
    if as_json:
        import dataclasses
        import json
        print(json.dumps(dataclasses.asdict(result)))
    else:
        fallback_check._print_table([result], live=False)
    assert _MARKER not in capsys.readouterr().out
    assert result.base_url == "http://127.0.0.1:8080"


def test_outbound_provider_summary_uses_known_names_only(monkeypatch):
    from agent.secret_sources import registry
    from gateway.outbound.send import _credential_provider_summary

    config = {"secrets": {"bitwarden": {}, _MARKER: {}}}
    sources = [SimpleNamespace(name=name, is_enabled=lambda cfg: False) for name in config["secrets"]]
    monkeypatch.setattr(registry, "list_sources", lambda: sources)
    assert _credential_provider_summary(config) == "bitwarden: disabled, plugin: disabled"


def test_status_outputs_only_public_names_and_availability(monkeypatch, capsys):
    from hermes_cli import status, status_auth

    monkeypatch.setattr(status, "_first_env_value", lambda _: _MARKER)
    monkeypatch.setattr(status, "_effective_provider_label", lambda: "Custom endpoint")
    status_auth._render_apikey_providers(None)
    output = capsys.readouterr().out
    assert "Z.AI / GLM" in output and "DeepInfra" in output and "configured" in output
    assert _MARKER not in output


def test_platform_setup_never_interpolates_a_prompted_secret(monkeypatch, capsys):
    from hermes_cli import setup, setup_platforms

    saved = {}
    monkeypatch.setattr(setup, "prompt", lambda *args, **kwargs: _MARKER)
    monkeypatch.setattr(setup, "save_env_value", saved.__setitem__)
    assert setup_platforms.save_prompted("EXAMPLE", "key", password=True, success_msg="Saved {value}") == _MARKER
    assert saved == {"EXAMPLE": _MARKER}
    output = capsys.readouterr().out
    assert "Saved" in output and _MARKER not in output


@pytest.mark.parametrize("decline", [True, False])
def test_raft_profile_kept_without_echo(monkeypatch, capsys, decline):
    from hermes_cli import cli_output, config, setup_platforms
    from plugins.platforms.raft import adapter

    saved, prompts = {}, []
    monkeypatch.setattr(config, "get_env_value", lambda _: _MARKER)
    monkeypatch.setattr(config, "save_env_value", saved.__setitem__)
    monkeypatch.setattr(setup_platforms, "declines_reconfigure", lambda *args: decline)
    monkeypatch.setattr(cli_output, "prompt", lambda *args, **kwargs: prompts.append((args, kwargs)) or "")
    adapter.interactive_setup()
    assert saved == ({} if decline else {"RAFT_PROFILE": _MARKER})
    assert _MARKER not in capsys.readouterr().out and _MARKER not in repr(prompts)


def test_vision_setup_saves_custom_model_without_echo(monkeypatch, capsys):
    from hermes_cli import tools_config, tools_config_providers as tools

    config, env = {}, {}
    answers = iter(("https://example.test", "synthetic input", _MARKER))
    monkeypatch.setattr(tools_config, "_prompt_choice", lambda *args: 2)
    monkeypatch.setattr(tools, "_prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(tools, "load_config", dict)
    monkeypatch.setattr(tools, "save_config", config.update)
    monkeypatch.setattr(tools, "save_env_value", env.__setitem__)
    tools._configure_vision_backend()
    assert config["auxiliary"]["vision"]["model"] == _MARKER
    assert env == {"OPENAI_API_KEY": "synthetic input"}
    output = capsys.readouterr().out
    assert "Vision set to custom endpoint" in output and _MARKER not in output and "synthetic input" not in output


def test_doctor_drift_shows_only_validated_counts(monkeypatch, capsys):
    from hermes_cli import config, doctor_config
    from hermes_cli.doctor_report import Finding

    monkeypatch.setattr(config, "read_user_config_raw", lambda _: {"agent": {"max_turns": 400}})
    monkeypatch.setattr(config, "load_env", lambda: {"HGNULL_MAX_ITERATIONS": _MARKER})
    doctor_config._drift_max_iterations_ghost(Finding(), False, None)
    output = capsys.readouterr().out
    assert "HGNULL_MAX_ITERATIONS=(invalid)" in output and "agent.max_turns=400" in output
    assert _MARKER not in output


@pytest.mark.parametrize("value", ["0", "-1", "infinity", "unlimited"])
def test_doctor_recognizes_unlimited_turn_limits(value):
    from hermes_cli.doctor_config import _iteration_limit_for_report

    assert _iteration_limit_for_report(value) == "unlimited"


def test_doctor_uses_only_catalog_provider_ids(monkeypatch):
    from hermes_cli import auth, doctor_config

    monkeypatch.setattr(auth, "resolve_provider", lambda _: _MARKER)
    monkeypatch.setattr(doctor_config, "_provider_credential_present", lambda _: True)
    source = doctor_config._config_credential_source({})
    assert source and _MARKER not in source
    assert doctor_config._provider_for_report("openrouter") == "openrouter"
