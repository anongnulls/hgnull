"""Shared ANSI color utilities for hgnull CLI modules."""

import os
import sys


def should_use_color() -> bool:
    """Return True when colored output is appropriate."""
    if os.environ.get("NO_COLOR") is not None or os.environ.get("TERM") == "dumb":
        return False
    return bool(sys.stdout.isatty())


class Colors:
    """Pure monochrome ANSI escape ladder (0% chromatic hue)."""
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[1m"
    GREEN = "\033[1m"
    YELLOW = "\033[2m"
    BLUE = ""
    MAGENTA = "\033[1m"
    CYAN = ""


def color(text: str, *codes) -> str:
    """Apply color codes to text (only when color output is appropriate)."""
    if not should_use_color():
        return text
    return "".join(codes) + text + Colors.RESET
