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
