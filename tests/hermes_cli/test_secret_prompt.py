import pytest

from hermes_cli.secret_prompt import _collect_masked_input, _posix_key_reader, masked_secret_prompt


def _run_collect(chars: str):
    output: list[str] = []
    iterator = iter(chars)

    def read_char() -> str:
        return next(iterator, "")

    def write(text: str) -> None:
        output.append(text)

    value = _collect_masked_input(
        read_char,
        write,
        "API key: ",
    )
    return value, "".join(output)


def test_collect_masked_input_shows_feedback_without_echoing_secret():
    value, output = _run_collect("secret\n")

    assert value == "secret"
    assert output == "API key: ******\r\n"
    assert "secret" not in output




def test_collect_masked_input_raises_keyboard_interrupt():
    output: list[str] = []

    with pytest.raises(KeyboardInterrupt):
        _collect_masked_input(
            lambda: "\x03",
            output.append,
            "API key: ",
        )

    assert "".join(output) == "API key: \r\n"


def test_masked_secret_prompt_falls_back_to_getpass_for_non_tty(monkeypatch):
    class NonTty:
        def isatty(self):
            return False

    monkeypatch.setattr("sys.stdin", NonTty())
    monkeypatch.setattr("sys.stdout", NonTty())
    monkeypatch.setattr("getpass.getpass", lambda prompt: f"value from {prompt}")

    assert masked_secret_prompt("API key: ") == "value from API key: "


@pytest.mark.platforms("posix")  # a raw pty is the terminal the POSIX prompt reads
def test_masked_prompt_on_a_terminal_keeps_key_sequences_out_of_the_secret(monkeypatch):
    """Arrow, Home and Delete keys pressed mid-secret are not typed into it (#64134)."""
    import os
    import tty

    master, slave = os.openpty()
    # The masked echo goes to a second terminal: a restore with TCSADRAIN waits for the input
    # terminal's unread output to drain, which never happens on macOS when nothing reads it.
    out_master, out_slave = os.openpty()
    real_setraw = tty.setraw

    def setraw_then_type(fd, *args):
        real_setraw(fd, *args)  # flushes pending input, so keys go in once the prompt is raw
        # Up arrow (CSI), Home (SS3), Delete (CSI with a parameter), Linux-console F1, a lone Escape.
        os.write(master, b"ab\x1b[Acd\x1bOHef\x1b[3~g\x1b[[A\x1bh\r")

    monkeypatch.setattr(tty, "setraw", setraw_then_type)
    # newline="\n" as POSIX sys.stdin has it: the default would hold a final "\r" back.
    term_in = os.fdopen(slave, "r", closefd=False, newline="\n", encoding="utf-8")  # windows-footgun: ok (a pty, posix-only)
    with term_in, os.fdopen(out_slave, "w", closefd=False, encoding="utf-8") as term_out:
        monkeypatch.setattr("sys.stdin", term_in)
        monkeypatch.setattr("sys.stdout", term_out)
        try:
            assert masked_secret_prompt("API key: ") == "abcdefgh"
        finally:
            for fd in (master, slave, out_master, out_slave):
                os.close(fd)


@pytest.mark.parametrize(("keys", "outcome"), [
    ("ab\x1b[\x03", KeyboardInterrupt), ("ab\x1b[1;\x03", KeyboardInterrupt), ("ab\x1bO\x03", KeyboardInterrupt),
    ("ab\x1b[", EOFError), ("ab\x1b[1\r", "ab"), ("ab\x1b[\rzz", "ab"),
])
def test_a_truncated_key_sequence_never_swallows_ctrl_c_enter_or_eof(keys, outcome):
    """A control key after an incomplete escape sequence still cancels, submits or ends the prompt."""
    chars = iter(keys)
    read_key = _posix_key_reader(lambda: next(chars, ""))
    if isinstance(outcome, str):
        assert _collect_masked_input(read_key, lambda _t: None, "API key: ") == outcome
    else:
        with pytest.raises(outcome):
            _collect_masked_input(read_key, lambda _t: None, "API key: ")


def test_skill_identifies_each_key_before_capture_without_repeating_prompts(monkeypatch):
    from types import SimpleNamespace
    from hermes_cli import callbacks, secret_prompt
    from tools import skills_tool, skills_tool_setup

    entries = [{"name": key, "prompt": "API key [private-description]"}
               for key in ("WEATHER_API_KEY", "MAPS_API_KEY")]
    output, before_entry, saved = [], [], {}

    def read(label):
        before_entry.append("".join(output) + label)
        output.clear()
        return "private-answer"

    def save(name, value):
        saved[name] = value
        return {"success": True}

    cli = SimpleNamespace()
    monkeypatch.setattr(callbacks, "cprint", output.append)
    monkeypatch.setattr(callbacks, "save_env_value_secure", save)
    monkeypatch.setattr(secret_prompt, "_stream_is_tty", lambda _: False)
    monkeypatch.setattr(secret_prompt.getpass, "getpass", read)
    capture = skills_tool._turn_secret_capture
    token = capture.set(lambda *args: callbacks.prompt_for_secret(cli, *args))
    try:
        result = skills_tool_setup._capture_required_environment_variables("demo", entries)
    finally:
        capture.reset(token)
    assert not result["missing_names"]
    assert saved == {entry["name"]: "private-answer" for entry in entries}
    assert len(before_entry) == 2
    for entry, visible in zip(entries, before_entry):
        assert entry["name"] in visible
    assert "private-" not in "".join(before_entry + output)


def test_secret_prompt_displays_keep_hint_without_disclosing_default(monkeypatch):
    from hermes_cli import secret_prompt

    monkeypatch.setattr(secret_prompt, "_stream_is_tty", lambda _: False)
    monkeypatch.setattr(secret_prompt.getpass, "getpass", lambda label: label)
    visible = masked_secret_prompt("API key [private] [Enter to keep current value]: ")
    assert "Enter keeps" in visible and "private" not in visible


@pytest.mark.parametrize("role", ["API_KEY\x1b[2J", "BAD\nPROMPT", "ghp_" + "Z" * 36])
def test_untrusted_credential_names_are_not_shown_or_requested(monkeypatch, role):
    from types import SimpleNamespace
    from hermes_cli import callbacks

    output = []
    monkeypatch.setattr(callbacks, "cprint", output.append)
    monkeypatch.setattr(callbacks, "masked_secret_prompt", lambda _: pytest.fail("unsafe credential label"))
    result = callbacks.prompt_for_secret(SimpleNamespace(), role, "private-description")
    assert result["skipped"] and role not in "".join(output)
