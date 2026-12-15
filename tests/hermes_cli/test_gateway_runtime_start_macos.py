"""Regression tests for macOS launchd opt-in in gateway_runtime_start."""
from __future__ import annotations

import subprocess
import sys
import time
from unittest.mock import MagicMock

from hermes_cli import gateway_runtime_start as start


def test_darwin_defaults_to_detached_popen_without_launchd(tmp_path, monkeypatch):
    home = tmp_path / ".hgnull"
    home.mkdir()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("HGNULL_MACOS_LAUNCHD_RUNTIME", raising=False)
    monkeypatch.setattr(start, "reap_in_background", lambda _proc: None)
    launchd_calls: list[tuple] = []
    monkeypatch.setattr(
        start,
        "start_gateway_job",
        lambda *a, **k: launchd_calls.append((a, k)) or MagicMock(),
    )
    popen_calls: list[tuple] = []
    fake_proc = MagicMock(spec=subprocess.Popen)
    monkeypatch.setattr(
        start.subprocess,
        "Popen",
        lambda *a, **k: popen_calls.append((a, k)) or fake_proc,
    )

    result = start.spawn_unmanaged_gateway(home, deadline=time.monotonic() + 30)

    assert result is fake_proc
    assert launchd_calls == []
    assert len(popen_calls) == 1
    assert popen_calls[0][1].get("start_new_session") is True


def test_darwin_uses_launchd_only_when_explicitly_opted_in(tmp_path, monkeypatch):
    home = tmp_path / ".hgnull"
    home.mkdir()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HGNULL_MACOS_LAUNCHD_RUNTIME", "1")
    fake_job = MagicMock()
    launchd_calls: list[tuple] = []
    monkeypatch.setattr(
        start,
        "start_gateway_job",
        lambda *a, **k: launchd_calls.append((a, k)) or fake_job,
    )
    popen_calls: list[tuple] = []
    monkeypatch.setattr(
        start.subprocess,
        "Popen",
        lambda *a, **k: popen_calls.append((a, k)) or MagicMock(),
    )

    result = start.spawn_unmanaged_gateway(home, deadline=time.monotonic() + 30)

    assert result is fake_job
    assert len(launchd_calls) == 1
    assert popen_calls == []
