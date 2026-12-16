"""Approval panel timing and destination, with simulated local readers only."""

import io
import os
import select
import sys
import threading

import pytest

from approval import prompt


@pytest.fixture(autouse=True)
def plain_prompt(monkeypatch):
    monkeypatch.setattr("prompt_toolkit.application.current.get_app_or_none", lambda: None)


def test_panel_is_visible_on_stdout_before_read(monkeypatch, capsys):
    seen = []

    def read(*args):
        seen.append((args, capsys.readouterr()))
        return "o"

    monkeypatch.setattr("builtins.input", read)
    assert prompt.prompt_dangerous_approval("echo example", "test action") == "once"
    args, panel = seen[0]
    assert not args
    assert "echo example" in panel.out and "test action" in panel.out
    assert "[o]nce" in panel.out and "echo example" not in panel.err
    assert "echo example" not in capsys.readouterr().out


def test_blocked_reader_cannot_display_panel_after_timeout(monkeypatch, capsys):
    unblock = threading.Event()
    finished = threading.Event()

    def delayed_input(*args):
        try:
            unblock.wait(3)
            if args:
                print(*args, file=sys.stderr)
            return "o"
        finally:
            finished.set()

    monkeypatch.setattr("builtins.input", delayed_input)
    try:
        assert prompt.prompt_dangerous_approval("echo expired", "test", timeout_seconds=0.1) == "timeout"
        panel = capsys.readouterr()
    finally:
        unblock.set()
        assert finished.wait(2)
    assert "echo expired" in panel.out
    assert "echo expired" not in capsys.readouterr().err


@pytest.mark.skipif(os.name != "posix", reason="POSIX terminal readiness")
def test_terminal_timeout_does_not_leave_reader_for_next_choice(monkeypatch, capsys):
    stream = io.StringIO("o\n")
    monkeypatch.setattr(stream, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdin", stream)
    ready = iter([[], [stream]])
    monkeypatch.setattr(select, "select", lambda *args: (next(ready), [], []))
    assert prompt.prompt_dangerous_approval("echo first", "test", timeout_seconds=1) == "timeout"
    assert stream.tell() == 0
    assert prompt.prompt_dangerous_approval("echo next", "test", timeout_seconds=1) == "once"
    output = capsys.readouterr().out
    assert output.count("echo first") == output.count("echo next") == 1
