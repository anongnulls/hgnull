"""Secret input prompts with masked typing feedback."""

from __future__ import annotations

import getpass
import os
import re
import sys
from collections.abc import Callable
from enum import Enum


_BACKSPACE_CHARS = {"\b", "\x7f"}
_ENTER_CHARS = {"\r", "\n"}
_EOF_CHARS = {"\x04", "\x1a", ""}  # "" == stream closed


def _collect_masked_input(
    read_char: Callable[[], str], write: Callable[[str], object], prompt: str, *, mask: str = "*",
) -> str:
    """Read one secret line while writing a mask character per typed char."""
    value: list[str] = []
    write(SecretPromptLabel.select(prompt).value)
    mask = _mask_character(mask)
    while True:
        ch = read_char()
        if ch in _ENTER_CHARS:
            write("\r\n")
            return "".join(value)
        if ch == "\x03":
            write("\r\n")
            raise KeyboardInterrupt
        if ch in _EOF_CHARS:
            write("\r\n")
            raise EOFError
        if ch in _BACKSPACE_CHARS:
            if value:
                value.pop()
                write("\b \b")
            continue
        if ch == "\x1b":
            # Terminals send escape-prefixed navigation/delete sequences; they must not become
            # secret text.
            continue
        value.append(ch)
        if mask:
            write(mask)


class SecretPromptLabel(str, Enum):
    """Fixed terminal labels. Prompt descriptions may contain account names and current values."""

    CODE = "Authorization code: "
    PASSWORD = "Password: "
    TOKEN = "Access token: "
    SLACK_BOT = "Slack bot token (xoxb-...): "
    SLACK_APP = "Slack app token (xapp-...): "
    A2A_PEERS = "Per-peer tokens (name:token, comma-separated, Enter keeps existing tokens): "
    A2A_BEARER = "Shared bearer token (blank to skip): "
    NO_KEY = "API key [blank = no key]: "
    OPTIONAL_KEY = "API key [optional]: "
    API_KEY = "API key: "
    KEEP = "New value (Enter keeps the current one): "
    SKIP = "Secret (empty Enter to skip): "
    DEFAULT = "Secret: "

    @classmethod
    def select(cls, description: str) -> SecretPromptLabel:
        if isinstance(description, cls):
            return description
        lowered = description.lower()
        if "enter to keep current value" in lowered:
            return cls.KEEP
        if "authorization code" in lowered:
            return cls.CODE
        if "password" in lowered:
            return cls.PASSWORD
        if "token" in lowered:
            return cls.TOKEN
        if "key" in lowered:
            if "blank = no key" in lowered:
                return cls.NO_KEY
            return cls.OPTIONAL_KEY if "optional" in lowered else cls.API_KEY
        if "enter keeps" in lowered:
            return cls.KEEP
        return cls.SKIP if "skip" in lowered else cls.DEFAULT


def credential_role(name: str) -> str | None:
    """Allow a bounded environment identifier, never a free-form skill description."""
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,95}", name):
        return None
    from hermes_cli.output_privacy import display_text
    return name if display_text(name) == name else None


def _mask_character(mask: str) -> str:
    return "•" if mask == "•" else ("*" if mask else "")


def masked_secret_prompt(prompt: str, *, mask: str = "*") -> str:
    """Prompt for a secret while showing masked typing feedback.

    Falls back to ``getpass.getpass`` when stdin/stdout are not interactive or when raw terminal
    handling is unavailable.
    """
    label = SecretPromptLabel.select(prompt)
    if not _stream_is_tty(sys.stdin) or not _stream_is_tty(sys.stdout):
        return getpass.getpass(label.value)
    masked = _masked_secret_prompt_windows if os.name == "nt" else _masked_secret_prompt_posix
    try:
        return masked(label, mask=_mask_character(mask))
    except (KeyboardInterrupt, EOFError):
        raise
    except Exception:
        return getpass.getpass(label.value)


def _stream_is_tty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _write(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _masked_secret_prompt_windows(prompt: str, *, mask: str) -> str:
    import msvcrt

    def read_char() -> str:
        ch = msvcrt.getwch()
        if ch in {"\x00", "\xe0"}:
            msvcrt.getwch()
            return "\x1b"
        return ch

    return _collect_masked_input(read_char, _write, prompt, mask=mask)


def _posix_key_reader(read: Callable[[], str]) -> Callable[[], str]:
    """Collapse each terminal key sequence read one char at a time into a single ESC.

    A raw POSIX terminal sends arrow, Home/End, Delete and function keys as ESC ``[`` params
    final-byte (CSI) or ESC ``O`` byte (SS3); the collector only drops the ESC, so the tail
    (``[A``) would be typed, masked, into the secret. Windows' ``getwch`` already folds them.
    """
    pending: list[str] = []

    def take() -> str:
        return pending.pop() if pending else read()

    def end_on_non_sequence(ch: str) -> bool:
        # Ctrl-C, Enter, EOF or text after a truncated sequence ends it and is still read as itself.
        if " " <= ch <= "~":
            return False
        pending.append(ch)
        return True

    def read_key() -> str:
        if (ch := take()) != "\x1b":
            return ch
        follow = take()
        if follow == "[":
            # Parameter/intermediate bytes (0x20-0x3F) run until a final byte in @..~;
            # the Linux console sends F1-F5 as ESC [ [ A..E, so a second "[" opens the same key.
            tail = take()
            if tail == "[":
                tail = take()
            while not end_on_non_sequence(tail) and not "@" <= tail <= "~":
                tail = take()
        elif follow == "O":
            end_on_non_sequence(take())
        else:
            # A lone Escape press: whatever was typed next (another ESC included) is still input.
            pending.append(follow)
        return "\x1b"

    return read_key


def _masked_secret_prompt_posix(prompt: str, *, mask: str) -> str:
    import termios
    import tty
    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        return _collect_masked_input(_posix_key_reader(lambda: sys.stdin.read(1)), _write, prompt, mask=mask)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
