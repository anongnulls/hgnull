"""Runtime identity contracts for ACP's human and machine surfaces."""

import asyncio
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import cast

import pytest

from acp_adapter import entry
from acp_adapter.gateway_server import GatewayACPAgent
from acp_adapter.server import HermesACPAgent
from acp_adapter.session import SessionState


def test_version_flag_displays_derived_version(monkeypatch, capsys):
    monkeypatch.setattr(
        "hermes_cli.version_info.get_version_info",
        lambda: SimpleNamespace(base_version="1.2.3", derived_version="1.2.3+4.gabcdef0"),
    )

    entry.main(["--version"])

    assert capsys.readouterr().out == "1.2.3+4.gabcdef0\n"


def test_version_slash_command_displays_derived_version(monkeypatch):
    monkeypatch.setattr(
        "hermes_cli.version_info.get_version_info",
        lambda: SimpleNamespace(base_version="1.2.3", derived_version="1.2.3+4.gabcdef0"),
    )

    agent = object.__new__(HermesACPAgent)
    state = cast(SessionState, SimpleNamespace(cwd="."))
    assert agent._handle_slash_command("/version", state) == "v1.2.3+4.gabcdef0"


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_type", [HermesACPAgent, GatewayACPAgent])
async def test_initialize_advertises_base_version(monkeypatch, agent_type):
    monkeypatch.setattr(
        "hermes_cli.version_info.get_version_info",
        lambda: SimpleNamespace(base_version="1.2.3", derived_version="1.2.3+4.gabcdef0"),
    )

    monkeypatch.setattr("acp_adapter.auth.detect_provider", lambda: "fixture")
    response = await object.__new__(agent_type).initialize()

    assert response.agent_info is not None
    assert response.agent_info.name == "hgnull"
    assert response.agent_info.version == "1.2.3"
    assert [method.id for method in response.auth_methods] == ["fixture", "hgnull-setup"]
    assert "hermes" not in response.model_dump_json().lower()


def test_outgoing_client_identity(monkeypatch):
    from agent.acp_client import _initialize_params

    monkeypatch.setattr("hermes_cli.version_info.get_version_info", lambda: SimpleNamespace(base_version="1.2.3"))
    assert _initialize_params()["clientInfo"] == {"name": "hgnull", "version": "1.2.3"}


@pytest.mark.asyncio
async def test_stdio_initialize_in_empty_profile(tmp_path, monkeypatch):
    """Keep the editor connection open until the server answers the first request."""
    from hermes_cli import version_info

    # The child reads real install metadata instead of the test suite's seeded cache.
    monkeypatch.setattr(version_info, "_cached_version_info", None)
    expected_version = version_info.get_version_info().base_version

    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "PYTHONPATH") if key in os.environ}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), HGNULL_HOME=str(tmp_path / ".hgnull"),
               LOCALAPPDATA=str(tmp_path / "AppData" / "Local"))
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "acp_adapter.entry", env=env, cwd=Path(__file__).resolve().parents[2],
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": 1, "clientCapabilities": {}}}
    try:
        process.stdin.write((json.dumps(request) + "\n").encode())
        await process.stdin.drain()
        line = await asyncio.wait_for(process.stdout.readline(), timeout=90)
        remaining, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode == 0
    assert not remaining.strip()
    assert b"hermes" not in (line + stderr).lower()
    result = json.loads(line)["result"]
    assert result["agentInfo"] == {"name": "hgnull", "version": expected_version}
    assert result["authMethods"][0]["id"] == "hgnull-setup"
    assert result["authMethods"][0]["args"] == ["--setup"]
