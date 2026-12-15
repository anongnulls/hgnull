from types import SimpleNamespace
from unittest.mock import MagicMock

from hermes_cli import anon_auth
from hermes_cli import cli_commands_mixin as commands
from hermes_cli.commands import COMMAND_REGISTRY


def _cli(monkeypatch, *, ready: bool = True):
    cli = SimpleNamespace(
        console=MagicMock(),
        _app=None,
        agent=None,
        model="old-model",
        requested_provider="auto",
        _active_agent_route_signature=("old",),
        _explicit_reasoning_config=None,
        _runtime_credentials_ready=lambda: ready,
    )
    cli._handle_login_command = commands.CLICommandsMixin._handle_login_command.__get__(cli)
    output: list[str] = []
    monkeypatch.setattr(commands, "_cp", lambda *lines: output.extend(lines))
    return cli, output


def test_login_command_routes_to_provider_setup_not_blocked_portal(monkeypatch):
    cli, output = _cli(monkeypatch, ready=True)
    called: list[bool] = []
    monkeypatch.setattr(
        anon_auth,
        "run_sign_in",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("anon_auth.run_sign_in must not be called")),
    )
    monkeypatch.setattr("hermes_cli.main.select_provider_and_model", lambda: called.append(True))
    monkeypatch.setattr(
        "hermes_cli.config.load_config",
        lambda: {"model": {"provider": "openai-codex", "default": "gpt-5-codex"}},
    )
    monkeypatch.setattr("hermes_cli.cli_model_switch_mixin._resolve_cli_reasoning", lambda _cli: None)

    cli._handle_login_command("/login")

    assert called == [True]
    assert cli.requested_provider == "openai-codex"
    assert cli.model == "gpt-5-codex"
    assert cli._active_agent_route_signature is None
    assert any("Provider configured" in line for line in output)


def test_login_command_handles_cancel_cleanly(monkeypatch):
    cli, output = _cli(monkeypatch)
    monkeypatch.setattr(
        "hermes_cli.main.select_provider_and_model",
        lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
    )

    cli._handle_login_command("/login")

    assert any("Setup cancelled" in line for line in output)


def test_login_command_resolves_through_cli_registry_with_neutral_description():
    from cli import HermesCLI

    assert HermesCLI._slash_handler("login") == ("_handle_login_command", True)
    login_def = next(c for c in COMMAND_REGISTRY if c.name == "login")
    assert "nous" not in login_def.description.lower()
    assert "provider" in login_def.description.lower()
