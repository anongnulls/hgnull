"""Approval panel timing and destination, with simulated local readers only."""

from contextlib import nullcontext
import os
import select
import sys
import threading
import time

import pytest

from approval import prompt


@pytest.fixture(autouse=True)
def plain_prompt(monkeypatch):
    monkeypatch.setattr("prompt_toolkit.application.current.get_app_or_none", lambda: None)


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(prompt, "_open_approval_terminal", lambda: nullcontext(sys.stdout))


def test_panel_is_visible_on_stdout_before_read(monkeypatch, capsys, terminal):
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


def test_blocked_reader_cannot_display_panel_after_timeout(monkeypatch, capsys, terminal):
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


@pytest.fixture
def terminal_pipe(monkeypatch):
    """Simulate canonical-mode reads, including a partial record from Ctrl-D."""
    if os.name != "posix":
        pytest.skip("POSIX terminal readiness")
    reader, writer = os.pipe()
    with os.fdopen(reader, encoding="utf-8") as stream, os.fdopen(writer, "wb", buffering=0) as sender:
        monkeypatch.setattr(stream, "isatty", lambda: True)
        monkeypatch.setattr(sys, "stdin", stream)
        yield stream, sender


def test_terminal_timeout_does_not_leave_reader_for_next_choice(terminal_pipe, capsys, terminal):
    stream, sender = terminal_pipe
    sender.write(b"o")
    # Release the old blocking readline even on a regression.
    rescue = threading.Timer(1, lambda: sender.write(b"\n"))
    rescue.start()
    try:
        started = time.monotonic()
        assert prompt.prompt_dangerous_approval("echo first", "test", timeout_seconds=0.1) == "timeout"
        assert time.monotonic() - started < 0.8
    finally:
        rescue.cancel()
        rescue.join()
    assert os.get_blocking(stream.fileno())
    sender.write(b"o\n")
    assert prompt.prompt_dangerous_approval("echo next", "test", timeout_seconds=1) == "once"
    output = capsys.readouterr().out
    assert output.count("echo first") == output.count("echo next") == 1


def test_terminal_consumes_text_already_buffered_in_stdin(terminal_pipe):
    stream, sender = terminal_pipe
    sender.write(b"prior\ns\n")
    assert stream.readline() == "prior\n"
    assert not select.select([stream], [], [], 0)[0]
    assert prompt._read_choice(0.1) == "s"
    assert os.get_blocking(stream.fileno())


def test_terminal_partial_answer_can_finish_before_deadline(terminal_pipe):
    stream, sender = terminal_pipe
    sender.write(b"on")
    finish = threading.Timer(0.05, lambda: sender.write(b"ce\nd\n"))
    finish.start()
    try:
        assert prompt._read_choice(1) == "once"
    finally:
        finish.join()
    assert prompt._read_choice(0.1) == "d"
    assert os.get_blocking(stream.fileno())


def test_redirected_streams_never_receive_an_approval(monkeypatch, capsys, caplog):
    answers = []
    monkeypatch.setattr("builtins.input", lambda: answers.append("o") or "o")
    result = prompt.prompt_dangerous_approval("echo private-action", "private-reason")
    captured = capsys.readouterr()
    assert result == "cancelled"
    assert not answers
    assert captured.out == ""
    for private in ("private-action", "private-reason"):
        assert private not in captured.out + captured.err + caplog.text


def test_timeout_notice_uses_the_actual_deadline(monkeypatch, capsys, terminal):
    monkeypatch.setattr(prompt._ctx, "_get_approval_timeout", lambda: 300)
    monkeypatch.setattr(prompt, "_read_choice", lambda timeout: None)
    assert prompt.prompt_dangerous_approval("echo sample", "test", timeout_seconds=90) == "timeout"
    output = capsys.readouterr().out
    assert prompt._ctx.format_approval_window(90) in output
    assert prompt._ctx.format_approval_window(300) not in output


def test_output_redirected_during_open_is_closed_without_writing(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    source = Mock()
    source.isatty.return_value = True
    source.fileno.return_value = 40
    destination = Mock(encoding="utf-8")
    destination.isatty.return_value = True
    destination.fileno.return_value = 41
    redirected = Mock()
    redirected.isatty.return_value = False
    duplicate = Mock(return_value=42)
    monkeypatch.setattr(prompt, "sys", SimpleNamespace(stdin=source, stdout=destination))
    monkeypatch.setattr(prompt, "os", SimpleNamespace(
        isatty=lambda fd: fd == 40, dup=duplicate, fdopen=lambda *a, **kw: redirected,
    ))
    with pytest.raises(OSError):
        prompt._open_approval_terminal()
    duplicate.assert_called_once_with(41)
    redirected.close.assert_called_once_with()
    redirected.write.assert_not_called()


def test_terminal_rejects_an_oversized_line_without_reusing_its_tail(terminal_pipe):
    stream, sender = terminal_pipe
    os.set_blocking(stream.fileno(), False)
    sender.write(b" " * 300 + b"o\nd\n")
    assert prompt._read_choice(1) == ""
    assert prompt._read_choice(1) == "d"
    assert not os.get_blocking(stream.fileno())


def test_terminal_eof_denies_without_waiting(terminal_pipe):
    stream, sender = terminal_pipe
    sender.close()
    assert prompt._read_choice(0.1) == ""
    assert os.get_blocking(stream.fileno())


@pytest.mark.skipif(os.name != "posix", reason="canonical POSIX terminal")
def test_unsubmitted_terminal_input_cannot_answer_next_prompt(monkeypatch, terminal):
    import termios

    master, slave = os.openpty()
    with os.fdopen(master, "wb", buffering=0) as keyboard, os.fdopen(slave, encoding="utf-8") as stream:
        assert termios.tcgetattr(stream)[3] & termios.ICANON
        monkeypatch.setattr(sys, "stdin", stream)
        keyboard.write(b"o")  # Still in the terminal line discipline, invisible to select().
        assert prompt.prompt_dangerous_approval("echo first", "test", timeout_seconds=0.1) == "timeout"
        assert os.get_blocking(slave)
        keyboard.write(b"\n")
        assert prompt.prompt_dangerous_approval("echo second", "test", timeout_seconds=1) == "deny"
        keyboard.write(b"o\n")
        assert prompt.prompt_dangerous_approval("echo third", "test", timeout_seconds=1) == "once"


def test_expiry_discards_text_already_decoded_by_wrapper(terminal_pipe):
    stream, sender = terminal_pipe
    sender.write(b"prior\no\n")
    assert stream.readline() == "prior\n"
    assert not select.select([stream], [], [], 0)[0]
    assert prompt._read_terminal_choice(stream, time.monotonic() - 1) is None
    assert os.get_blocking(stream.fileno())
    sender.write(b"d\n")
    assert prompt._read_choice(1) == "d"


def test_late_completed_line_does_not_discard_a_separate_answer(terminal_pipe, monkeypatch):
    from types import SimpleNamespace

    stream, sender = terminal_pipe
    sender.write(b"o\nd\n")
    clock = iter([0.0, 2.0])
    with monkeypatch.context() as patch:
        patch.setattr(prompt, "time", SimpleNamespace(monotonic=lambda: next(clock)))
        assert prompt._read_terminal_choice(stream, 1.0) is None
    assert prompt._read_choice(1) == "d"
