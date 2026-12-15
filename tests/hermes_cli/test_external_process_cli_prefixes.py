"""Native CLI discovery uses only the explicit executable or a directory on PATH."""

from __future__ import annotations

import subprocess

import pytest

from providers import register_provider
from providers.base import ProviderProfile

register_provider(
    ProviderProfile(
        name="claude-cli-acp-test",
        display_name="Claude CLI (test)",
        base_url="process://claude-cli-acp-test",
        auth_type="external_process",
        process_command="claude",
    )
)


def _install(directory) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "claude"
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    return str(exe)


@pytest.fixture
def service_launch(tmp_path, monkeypatch):
    """The user's home holds ``~/.local/bin/claude``; the process PATH carries no install prefix."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    return _install(tmp_path / ".local" / "bin")


@pytest.mark.platforms("posix")  # HOME-relative prefixes and the exec bit are the POSIX layout
def test_external_process_provider_finds_claude_in_an_install_prefix(service_launch, tmp_path, monkeypatch):
    from hermes_cli.auth import get_external_process_provider_status, resolve_external_process_provider_credentials

    assert not get_external_process_provider_status("claude-cli-acp-test")["configured"]
    prefix = tmp_path / ".local" / "bin"
    monkeypatch.setenv("PATH", str(prefix))
    assert resolve_external_process_provider_credentials("claude-cli-acp-test")["command"] == service_launch
    status = get_external_process_provider_status("claude-cli-acp-test")
    assert (status["configured"], status["resolved_command"]) == (True, service_launch)

    # The first matching directory on PATH wins.
    on_path = _install(tmp_path / "path-bin")
    monkeypatch.setenv("PATH", f"{tmp_path / 'path-bin'}:{prefix}")
    assert resolve_external_process_provider_credentials("claude-cli-acp-test")["command"] == on_path


@pytest.mark.platforms("posix")
def test_native_provider_lookup_does_not_run_setup_token(service_launch, monkeypatch):
    from hermes_cli.auth import get_external_process_provider_status

    def unexpected_execution(*a, **k):
        pytest.fail("CLI discovery must not launch sign-in")

    monkeypatch.setattr(subprocess, "Popen", unexpected_execution)
    monkeypatch.setenv("HGNULL_CLAUDE_CODE_PATH", service_launch)
    status = get_external_process_provider_status("claude-code")
    assert status["configured"]
    assert status["resolved_command"] == service_launch
    assert not status.get("auth_verified")
