"""Native executable discovery does not issue a version probe or borrow its identity."""

import subprocess
from unittest.mock import patch

import pytest

from agent import anthropic_adapter as adapter


@pytest.mark.parametrize("name", ["claude", "claude-code"])
@pytest.mark.parametrize("on_path", [False, True])
def test_find_native_cli_without_execution(monkeypatch, tmp_path, on_path, name):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / "chosen" if on_path else tmp_path / ".local" / "bin"
    directory.mkdir(parents=True)
    cli = directory / name
    cli.touch(mode=0o700)
    monkeypatch.setenv("PATH", str(directory) if on_path else str(tmp_path / "missing"))
    with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected execution")):
        assert adapter.find_claude_code_cli(name) == (str(cli) if on_path else None)
        assert adapter.find_claude_code_cli("unrelated") is None


def test_bearer_header_does_not_claim_to_be_another_application():
    with patch.object(adapter, "_anthropic_sdk") as sdk:
        adapter.build_anthropic_client("eyJ-test-only")
        headers = sdk.Anthropic.call_args.kwargs["default_headers"]
    assert headers["User-Agent"] == "client"
    assert "x-app" not in headers
    assert "claude-code" not in headers["anthropic-beta"]
