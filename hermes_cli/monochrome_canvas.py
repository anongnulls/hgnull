"""Monochrome terminal colors, appearance reports and canvas lifetime.

The inline prompt paints its own cells. Only a fullscreen application may
change the terminal defaults, which also affect pre-existing scrollback.
"""

from __future__ import annotations

import asyncio
import atexit
from collections.abc import Callable
from dataclasses import dataclass
import os
import re
import signal
import subprocess
import sys
from typing import Any, TextIO

from rich.console import Console
from rich.theme import Theme as RichTheme


@dataclass(frozen=True)
class CanvasPalette:
    polarity: str  # "dark" | "light"
    bg: str
    bg_subtle: str
    peak: str
    fg: str
    fg_secondary: str
    fg_muted: str
    border: str
    border_accent: str
    border_muted: str
    cursor: str


DARK_CANVAS = CanvasPalette(
    polarity="dark",
    bg="#000000",
    bg_subtle="#0D0D0D",
    peak="#FFFFFF",
    fg="#EBEBEB",
    fg_secondary="#B0B0B0",
    fg_muted="#787878",
    border="#787878",
    border_accent="#B0B0B0",
    border_muted="#787878",
    cursor="#FFFFFF",

)

LIGHT_CANVAS = CanvasPalette(
    polarity="light",
    bg="#FFFFFF",
    bg_subtle="#F5F5F5",
    peak="#000000",
    fg="#141414",
    fg_secondary="#525252",
    fg_muted="#737373",
    border="#737373",
    border_accent="#525252",
    border_muted="#737373",
    cursor="#000000",

)

# Only image payloads carry literal RGB through prompt_toolkit's zero-width
# escape delimiters. Their exact colors identify Kitty images or their pixels.
_SGR_RE = re.compile(
    r"\001\x1b\[38;2;\d{1,3};\d{1,3};\d{1,3}m"
    r"(?:\x1b\[48;2;\d{1,3};\d{1,3};\d{1,3}m)?\002(?=[\U0010eeee▀▄])"
    r"|(?:\x1b\[|\x9b)([0-9;:]*)m"
)
_PALETTE_OSC = re.compile(r"(?:\x1b\]|\x9d)(?:4|10[0-9]?|11[0-9]?|12)(?:;[^\x07\x1b\x9c]*)?(?:\x07|\x1b\\|\x9c)")
_TRUE_RE = re.compile(r"^(?:1|true|yes|on)$", re.IGNORECASE)
_FALSE_RE = re.compile(r"^(?:0|false|no|off)$", re.IGNORECASE)
_CANVAS_REVISION = 0

_CANVAS_ACTIVE: bool = False
_CANVAS_INLINE: bool = False
_CANVAS_POLARITY: str = "dark"
_ATEXIT_REGISTERED: bool = False
_SIGNALS_INSTALLED: bool = False
_MACOS_APPEARANCE_CACHE: str | None = None
_PREV_SIGNAL_HANDLERS: dict[int, Any] = {}


def _detect_macos_appearance(*, refresh: bool = False) -> str | None:
    """Query macOS system appearance (live when refresh=True) for Apple Terminal / OS watcher."""
    global _MACOS_APPEARANCE_CACHE
    if sys.platform != "darwin":
        return None
    if not refresh and _MACOS_APPEARANCE_CACHE is not None:
        return _MACOS_APPEARANCE_CACHE or None
    try:
        res = subprocess.run(
            ["defaults", "read", "-g", "AppleInterfaceStyle"],
            capture_output=True,
            text=True,
            timeout=0.15,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip().lower() == "dark":
            _MACOS_APPEARANCE_CACHE = "dark"
        elif res.returncode == 1:
            _MACOS_APPEARANCE_CACHE = "light"
        else:
            _MACOS_APPEARANCE_CACHE = ""
    except Exception:
        _MACOS_APPEARANCE_CACHE = ""
    return _MACOS_APPEARANCE_CACHE or None


def _detect_os_appearance(*, refresh: bool = False) -> str | None:
    """Read local system preferences. Over SSH only the terminal knows the client's theme."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return None
    if sys.platform == "darwin":
        return _detect_macos_appearance(refresh=refresh)
    if not sys.platform.startswith("linux") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return None
    try:
        result = subprocess.run(
            [
                "gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop",
                "--object-path", "/org/freedesktop/portal/desktop",
                "--method", "org.freedesktop.portal.Settings.Read",
                "org.freedesktop.appearance", "color-scheme",
            ],
            capture_output=True, text=True, timeout=0.5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"\buint32\s+([12])\b", result.stdout)
    if result.returncode == 0 and match:
        return "dark" if match[1] == "1" else "light"
    return None


def _appearance_override() -> str | None:
    for key in ("HGNULL_TUI_THEME", "HGNULL_THEME"):
        value = os.getenv(key, "").strip().lower()
        if value in ("dark", "light"):
            return value
    for key in ("HGNULL_TUI_LIGHT", "HGNULL_LIGHT"):
        value = os.getenv(key, "").strip()
        if _TRUE_RE.match(value):
            return "light"
        if _FALSE_RE.match(value):
            return "dark"
    return None


def detect_canvas_polarity(skin_name: str | None = None, *, refresh: bool = False) -> str:
    """Resolve colors without issuing probes or reading the keyboard from a style lookup."""
    if _CANVAS_ACTIVE and not refresh:
        return _CANVAS_POLARITY
    override = _appearance_override()
    if override:
        return override
    if skin_name in ("daylight", "warm-lightmode"):
        return "light"
    # The portal is contacted only by the background watcher.
    if sys.platform == "darwin":
        return _detect_os_appearance(refresh=refresh) or "dark"
    return "dark"


_MODE_QUERY = "\x1b[?2031h\x1b[?996n"
_MODE_REPLY = "\x1b[?997;"
_OSC_REPLY = "\x1b]11;rgb:"
_REPORT = re.compile(
    r"\x1b\[\?997;([12])n|\x1b\]11;rgb:"
    r"([a-fA-F0-9]{1,4})/([a-fA-F0-9]{1,4})/([a-fA-F0-9]{1,4})(?:\x07|\x1b\\)"
)


class _AppearanceParser:
    """Filter only terminal appearance replies from this application's VT input."""

    def __init__(self, parser: Any, on_report: Callable[[str, str], None]) -> None:
        self.parser = parser
        self.on_report = on_report
        self.pending = ""

    def __getattr__(self, name: str) -> Any:
        return getattr(self.parser, name)

    def feed(self, data: str) -> None:
        data, self.pending = self.pending + data, ""
        offset = 0
        for match in _REPORT.finditer(data):
            if match.start() > offset:
                self.parser.feed(data[offset:match.start()])
            offset = match.end()
            if self.parser._in_bracketed_paste:
                self.parser.feed(match[0])
            elif match[1]:
                self.on_report("mode", "dark" if match[1] == "1" else "light")
            else:
                r, g, b = [int(c, 16) / (16 ** len(c) - 1) for c in match.groups()[1:]]
                luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
                self.on_report("osc", "light" if luminance >= 0.5 else "dark")
        # A reply can span reads. Keep only a plausible, bounded prefix and
        # hand it back at the usual escape timeout if it was a real keystroke.
        tail = data[offset:]
        pos = tail.rfind("\x1b", 0, -1 if tail.endswith("\x1b") and _OSC_REPLY in tail else None)
        if pos >= 0 and len(tail) - pos <= 28:
            suffix = tail[pos:]
            if (_MODE_REPLY.startswith(suffix) or _OSC_REPLY.startswith(suffix)
                    or suffix in (_MODE_REPLY + "1", _MODE_REPLY + "2")
                    or suffix.startswith(_OSC_REPLY)):
                self.pending = suffix
                tail = tail[:pos]
        if tail:
            self.parser.feed(tail)

    def flush(self) -> None:
        if self.pending:
            self.parser.feed(self.pending)
            self.pending = ""
        self.parser.flush()


def refresh_canvas_appearance() -> None:
    """Re-enable push reports after a resume or a return to the default skin."""
    global _CANVAS_REVISION
    _CANVAS_REVISION += 1


async def _watch_appearance(app: Any, redraw: Callable[[], None]) -> None:
    """Use push notifications first, then a local OS watcher, then background luminance."""
    generation = -1
    terminal = system = None
    output = app.output.stdout
    original = app.input.vt100_parser

    def apply(polarity: str) -> None:
        global _CANVAS_POLARITY
        if _CANVAS_ACTIVE and generation == _CANVAS_REVISION and polarity != _CANVAS_POLARITY:
            _CANVAS_POLARITY = polarity
            redraw()

    def report(source: str, polarity: str) -> None:
        nonlocal terminal
        if source == "mode":
            terminal = polarity
            apply(polarity)
        elif not terminal and not system:
            apply(polarity)

    parser = _AppearanceParser(original, report)
    try:
        while True:
            if _CANVAS_ACTIVE and _CANVAS_INLINE and not _appearance_override():
                if generation != _CANVAS_REVISION:
                    generation = _CANVAS_REVISION
                    terminal = system = None
                    app.input.vt100_parser = parser
                    _write_tty(_MODE_QUERY, output)
                    await asyncio.sleep(0.1)
                if not terminal and _CANVAS_ACTIVE and generation == _CANVAS_REVISION:
                    system = await asyncio.to_thread(_detect_os_appearance, refresh=True)
                    if not terminal and _CANVAS_ACTIVE and generation == _CANVAS_REVISION:
                        if system:
                            apply(system)
                        else:
                            _write_tty("\x1b]11;?\x07", output)
            # Keep filtering late replies when the skin changes. A delayed
            # OSC terminator would otherwise act like the editor shortcut.
            await asyncio.sleep(1)
    finally:
        if app.input.vt100_parser is parser:
            app.input.vt100_parser = original


def bind_canvas_appearance(app: Any, redraw: Callable[[], None]) -> None:
    """Start after entering raw mode, with cancellation owned by prompt_toolkit."""
    if getattr(getattr(app, "input", None), "vt100_parser", None) is None:
        return
    if not getattr(app.output, "stdout", None):
        return
    app.pre_run_callables.append(
        lambda: app.create_background_task(_watch_appearance(app, redraw))
    )


def get_canvas_palette(polarity: str | None = None) -> CanvasPalette:
    pol = polarity or (_CANVAS_POLARITY if _CANVAS_ACTIVE else detect_canvas_polarity())
    return LIGHT_CANVAS if pol == "light" else DARK_CANVAS


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_sgr(code: int, color: str) -> str:
    r, g, b = _hex_to_rgb(color)
    return f"\x1b[{code};2;{r};{g};{b}m"


def canvas_sgr(palette: CanvasPalette | None = None, *, truecolor: bool | None = None) -> tuple[str, str]:
    """Always emit exact RGB, including through multiplexers. Keep the legacy keyword for callers."""
    pal = palette or get_canvas_palette()
    return _rgb_sgr(48, pal.bg), _rgb_sgr(38, pal.fg)


def _xterm_256_to_rgb(idx: int) -> tuple[int, int, int]:
    if idx >= 232:
        v = 8 + (idx - 232) * 10
        return v, v, v
    if idx >= 16:
        levels = (0, 95, 135, 175, 215, 255)
        off = idx - 16
        return levels[(off // 36) % 6], levels[(off // 6) % 6], levels[off % 6]
    # Basic ANSI 0..15 approximate sRGB
    basic = (
        (0, 0, 0), (194, 54, 33), (37, 188, 36), (173, 173, 39),
        (73, 46, 225), (211, 56, 211), (51, 187, 200), (203, 204, 205),
        (129, 131, 131), (252, 57, 31), (49, 231, 34), (234, 236, 35),
        (88, 51, 255), (249, 53, 248), (20, 240, 240), (233, 235, 235),
    )
    return basic[idx] if 0 <= idx < 16 else (235, 235, 235)


def _foreground(rgb: tuple[int, int, int], pal: CanvasPalette) -> str:
    r, g, b = rgb
    level = 0.2126 * r + 0.7152 * g + 0.0722 * b
    tiers = (pal.peak, pal.fg, pal.fg_secondary, pal.fg_muted)
    return min(tiers, key=lambda color: abs(int(color[1:3], 16) - level))


def _rewrite_sgr_params(params: str, pal: CanvasPalette, bg_ansi: str, fg_ansi: str) -> str:
    """Map ANSI, indexed and RGB SGR onto the same four colors used by the prompt."""
    parts = iter(params.split(";"))
    styles = []
    fg = bg = None
    for part in parts:
        head, *sub = part.split(":")
        # A long malformed numeric field must not break rendering the entire line.
        if len(head) > 5:
            continue
        code = int(head or 0)
        if code == 0:
            styles = ["0"]
            fg = bg = None
        elif code == 39:
            fg = _hex_to_rgb(pal.fg)
        elif code == 49:
            bg = _hex_to_rgb(pal.bg)
        elif code in (38, 48, 58):
            # ECMA-48 colon form includes an optional color-space identifier.
            values = iter(sub) if sub else parts
            mode = next(values, "")
            if mode == "2":
                if len(sub) > 4:
                    next(values, "")
                components = [next(values, "") for _ in range(3)]
            elif mode == "5":
                components = [next(values, "")]
            else:
                continue
            if not all(c.isdigit() and len(c) <= 3 and int(c) <= 255 for c in components):
                continue
            rgb = _xterm_256_to_rgb(int(components[0])) if mode == "5" else tuple(map(int, components))
            if code == 38:
                fg = rgb
            elif code == 48:
                bg = rgb
            # 58 (underline color) inherits the neutral text color.
        elif 30 <= code <= 37 or 90 <= code <= 97:
            fg = _xterm_256_to_rgb(code - (30 if code < 90 else 82))
        elif 40 <= code <= 47 or 100 <= code <= 107:
            bg = _xterm_256_to_rgb(code - (40 if code < 100 else 92))
        else:
            styles.append(part)

    result = f"\x1b[{';'.join(styles)}m" if styles else ""
    if "0" in styles:
        result += bg_ansi + fg_ansi
    if bg == _hex_to_rgb(pal.peak) and fg == _hex_to_rgb(pal.bg):
        return result + _rgb_sgr(48, pal.peak) + _rgb_sgr(38, pal.bg)
    if bg is not None:
        result += bg_ansi if bg == _hex_to_rgb(pal.bg) else _rgb_sgr(48, pal.bg_subtle)
    if fg is not None:
        result += _rgb_sgr(38, _foreground(fg, pal))
    return result


_MONO_EMOJI_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("\u2705", "✓"),
    ("\u274c", "×"),
    ("\u274e", "×"),
    ("\u26a0\ufe0f", "!"),
    ("\u26a0", "!"),
    ("\u2139\ufe0f", "i"),
    ("\u2139", "i"),
    ("\u2757", "!"),
    ("\u2755", "!"),
    ("\u2753", "?"),
    ("\u2754", "?"),
    ("\u26a1\ufe0f", "!"),
    ("\u26a1", "!"),
    ("\u23f3", "..."),
    ("\u231b", "..."),
    ("\u2728", "*"),
    ("\u2b50", "*"),
    ("\U0001f7e2", "●"),
    ("\U0001f7e1", "◐"),
    ("\U0001f7e0", "◐"),
    ("\U0001f534", "!"),
    ("\U0001f535", "●"),
    ("\u26aa", "◌"),
    ("\u26ab", "●"),
)
_MONO_KEEP_GLYPHS = frozenset("✓✔✗✘✕✖×●◐◌○◉▸▾◂▴•─│▎▌")
_CHROMATIC_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u26FF\u2700-\u27BF]\ufe0f?|\ufe0f"
)


def sanitize_monochrome_symbols(text: str) -> str:
    """Replace chromatic Unicode emoji glyphs with plain monochrome symbols."""
    if not text:
        return text
    out = text
    for emoji, replacement in _MONO_EMOJI_REPLACEMENTS:
        if emoji in out:
            out = out.replace(emoji, replacement)
    if "\ufe0f" in out or _CHROMATIC_EMOJI_RE.search(out):
        def _repl(match: re.Match[str]) -> str:
            base = match.group(0).replace("\ufe0f", "")
            return base if base in _MONO_KEEP_GLYPHS else ""

        out = _CHROMATIC_EMOJI_RE.sub(_repl, out)
    return out


def paint_canvas_line(
    line: str,
    *,
    palette: CanvasPalette | None = None,
    truecolor: bool | None = None,
    erase_eol: bool = True,
) -> str:
    """Paint a single terminal line on the monochrome canvas with zero ANSI leaks."""
    pal = palette or get_canvas_palette()
    bg_ansi, fg_ansi = canvas_sgr(pal)
    sanitized = sanitize_monochrome_symbols(_PALETTE_OSC.sub("", line))
    rewritten = _SGR_RE.sub(
        lambda m: m[0] if m[1] is None else _rewrite_sgr_params(m[1], pal, bg_ansi, fg_ansi),
        sanitized,
    )
    tail = f"{bg_ansi}\x1b[K" if erase_eol else ""
    return f"{bg_ansi}{fg_ansi}{rewritten}{tail}"


def paint_canvas_text(
    text: str,
    *,
    palette: CanvasPalette | None = None,
    truecolor: bool | None = None,
    erase_eol: bool = True,
) -> str:
    """Paint multi-line ANSI output onto the monochrome canvas."""
    if not text:
        return text
    pal = palette or get_canvas_palette()
    lines = text.split("\n")
    painted = [
        paint_canvas_line(ln, palette=pal, erase_eol=erase_eol)
        for ln in lines
    ]
    return "\n".join(painted)


def is_canvas_active() -> bool:
    return _CANVAS_ACTIVE


def _write_tty(seq: str, stream: TextIO | None = None) -> None:
    target = stream or sys.stdout
    try:
        if not target.isatty():
            return
    except Exception:
        return
    try:
        fd = target.fileno()
        os.write(fd, seq.encode("utf-8"))
        return
    except Exception:
        pass
    try:
        target.write(seq)
        target.flush()
    except Exception:
        pass


def _install_canvas_signal_handlers() -> None:
    """Ensure OSC 110/111/112 + cursor + Mode 2031 restore runs on SIGINT/SIGTERM/SIGHUP/SIGCONT."""
    global _SIGNALS_INSTALLED
    if _SIGNALS_INSTALLED:
        return
    _SIGNALS_INSTALLED = True

    def _restore_and_chain(signum: int, frame: Any) -> None:
        exit_canvas()
        prev = _PREV_SIGNAL_HANDLERS.get(signum)
        if callable(prev):
            prev(signum, frame)
        elif prev == signal.SIG_DFL:
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    def _handle_sigcont(signum: int, frame: Any) -> None:
        if _CANVAS_ACTIVE:
            pol = detect_canvas_polarity(refresh=True)
            pal = get_canvas_palette(pol)
            if not _CANVAS_INLINE:
                _write_tty(
                    f"\x1b[?2031h\x1b[?996n\x1b]10;{pal.fg}\x07\x1b]11;{pal.bg}\x07\x1b]12;{pal.cursor}\x07\x1b[2 q"
                )
        prev = _PREV_SIGNAL_HANDLERS.get(signum)
        if callable(prev):
            prev(signum, frame)

    for sig_name in ("SIGINT", "SIGTERM", "SIGHUP"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            _PREV_SIGNAL_HANDLERS[sig] = signal.getsignal(sig)
            signal.signal(sig, _restore_and_chain)
        except Exception:
            pass
    sigcont = getattr(signal, "SIGCONT", None)
    if sigcont is not None:
        try:
            _PREV_SIGNAL_HANDLERS[sigcont] = signal.getsignal(sigcont)
            signal.signal(sigcont, _handle_sigcont)
        except Exception:
            pass


def enter_canvas(
    *,
    polarity: str | None = None,
    clear_screen: bool = True,
    inline: bool = False,
    stream: TextIO | None = None,
) -> CanvasPalette:
    """Configure the terminal with monochrome ground colors and block cursor.

    In ``inline=True`` (scrollback) mode, omits global OSC 11/10/12 so prior
    terminal scrollback is never clobbered, painting explicit cell-RGB ground instead.
    """
    global _CANVAS_ACTIVE, _CANVAS_INLINE, _CANVAS_POLARITY, _ATEXIT_REGISTERED
    target = stream or sys.stdout
    pol = polarity or detect_canvas_polarity()
    pal = get_canvas_palette(pol)
    try:
        if not target.isatty():
            return pal
    except Exception:
        return pal

    _CANVAS_POLARITY = pol
    _CANVAS_INLINE = inline
    _CANVAS_ACTIVE = True
    if not _ATEXIT_REGISTERED:
        atexit.register(exit_canvas)
        _ATEXIT_REGISTERED = True
    _install_canvas_signal_handlers()

    bg_ansi, fg_ansi = canvas_sgr(pal)
    if inline:
        # Defer the query until the application owns the input stream.
        refresh_canvas_appearance()
        seq = f"{bg_ansi}{fg_ansi}"
    else:
        seq = (
            "\x1b[?2031h\x1b[?996n"
            f"\x1b]10;{pal.fg}\x07"
            f"\x1b]11;{pal.bg}\x07"
            f"\x1b]12;{pal.cursor}\x07"
            "\x1b[2 q"
            f"{bg_ansi}{fg_ansi}"
        )
        if clear_screen:
            seq += "\x1b[2J\x1b[H"
    _write_tty(seq, target)
    return pal


def exit_canvas(stream: TextIO | None = None) -> None:
    """Restore host terminal defaults (OSC 111/110/112, Mode 2031 off, default cursor, SGR reset)."""
    global _CANVAS_ACTIVE, _CANVAS_INLINE
    if not _CANVAS_ACTIVE:
        return
    was_inline = _CANVAS_INLINE
    _CANVAS_ACTIVE = False
    _CANVAS_INLINE = False
    if was_inline:
        _write_tty("\x1b[?2031l\x1b[0m", stream)
    else:
        _write_tty("\x1b[?2031l\x1b]111\x07\x1b]110\x07\x1b]112\x07\x1b[0 q\x1b[0m", stream)


def build_monochrome_rich_theme(palette: CanvasPalette | None = None) -> RichTheme:
    """Pure R == G == B Rich Theme suppressing all default chromatic Rich highlight/markdown colors."""
    pal = palette or get_canvas_palette()
    bg = pal.bg
    subtle = pal.bg_subtle
    peak = pal.peak
    fg = pal.fg
    sec = pal.fg_secondary
    muted = pal.fg_muted
    border = pal.border

    return RichTheme(
        {
            "none": f"{fg} on {bg}",
            "default": f"{fg} on {bg}",
            "dim": f"{muted} on {bg}",
            "bold": f"bold {peak} on {bg}",
            "italic": f"italic {fg} on {bg}",
            "rule.line": f"{border} on {bg}",
            "rule.text": f"{sec} on {bg}",
            "panel.border": f"{border} on {bg}",
            "table.header": f"bold {peak} on {bg}",
            "table.footer": f"{sec} on {bg}",
            "table.cell": f"{fg} on {bg}",
            "table.title": f"bold {peak} on {bg}",
            "table.caption": f"{muted} on {bg}",
            "status.spinner": f"{sec} on {bg}",
            # Neutralize ReprHighlighter / JSON / Inspector chromatic defaults
            "repr.str": f"{fg} on {bg}",
            "repr.number": f"{fg} on {bg}",
            "repr.number_complex": f"{fg} on {bg}",
            "repr.bool_true": f"bold {peak} on {bg}",
            "repr.bool_false": f"{sec} on {bg}",
            "repr.none": f"{muted} on {bg}",
            "repr.url": f"underline {sec} on {bg}",
            "repr.uuid": f"{sec} on {bg}",
            "repr.path": f"{sec} on {bg}",
            "repr.filename": f"bold {peak} on {bg}",
            "repr.attrib_name": f"{sec} on {bg}",
            "repr.attrib_value": f"{fg} on {bg}",
            "repr.attrib_equal": f"{muted} on {bg}",
            "repr.tag_start": f"{muted} on {bg}",
            "repr.tag_name": f"bold {peak} on {bg}",
            "repr.tag_contents": f"{fg} on {bg}",
            "repr.tag_end": f"{muted} on {bg}",
            "repr.brace": f"{muted} on {bg}",
            "repr.comma": f"{muted} on {bg}",
            "repr.ipv4": f"{sec} on {bg}",
            "repr.ipv6": f"{sec} on {bg}",
            "repr.eui48": f"{sec} on {bg}",
            "repr.eui64": f"{sec} on {bg}",
            "repr.call": f"bold {peak} on {bg}",
            "repr.ellipsis": f"{muted} on {bg}",
            "json.brace": f"{muted} on {bg}",
            "json.bool_true": f"bold {peak} on {bg}",
            "json.bool_false": f"{sec} on {bg}",
            "json.null": f"{muted} on {bg}",
            "json.number": f"{fg} on {bg}",
            "json.str": f"{fg} on {bg}",
            "json.key": f"bold {peak} on {bg}",
            # Markdown monochrome typography palette
            "markdown.text": f"{fg} on {bg}",
            "markdown.paragraph": f"{fg} on {bg}",
            "markdown.h1": f"bold {peak} on {bg}",
            "markdown.h1.border": f"{border} on {bg}",
            "markdown.h2": f"bold {peak} on {bg}",
            "markdown.h3": f"bold {fg} on {bg}",
            "markdown.h4": f"bold {sec} on {bg}",
            "markdown.h5": f"{sec} on {bg}",
            "markdown.h6": f"{muted} on {bg}",
            "markdown.strong": f"bold {peak} on {bg}",
            "markdown.em": f"italic {fg} on {bg}",
            "markdown.code": f"{peak} on {subtle}",
            "markdown.code_block": f"{fg} on {subtle}",
            "markdown.block_quote": f"italic {sec} on {bg}",
            "markdown.list": f"{fg} on {bg}",
            "markdown.item": f"{fg} on {bg}",
            "markdown.item.bullet": f"{sec} on {bg}",
            "markdown.item.number": f"{sec} on {bg}",
            "markdown.hr": f"{border} on {bg}",
            "markdown.link": f"underline {sec} on {bg}",
            "markdown.link_url": f"{muted} on {bg}",
            # Progress / bars / logging
            "bar.back": f"{border} on {bg}",
            "bar.complete": f"{peak} on {bg}",
            "bar.finished": f"{peak} on {bg}",
            "bar.pulse": f"{sec} on {bg}",
            "progress.description": f"{fg} on {bg}",
            "progress.percentage": f"{sec} on {bg}",
            "progress.remaining": f"{muted} on {bg}",
            "progress.elapsed": f"{muted} on {bg}",
            "logging.level.debug": f"{muted} on {bg}",
            "logging.level.info": f"{sec} on {bg}",
            "logging.level.warning": f"bold {sec} on {bg}",
            "logging.level.error": f"bold {bg} on {peak}",
            "logging.level.critical": f"bold {bg} on {peak}",
        },
        inherit=True,
    )


def make_monochrome_console(**kwargs: Any) -> Console:
    """Create a Rich Console locked to the pure monochrome theme (no chromatic highlight)."""
    pal = get_canvas_palette()
    kwargs.setdefault("theme", build_monochrome_rich_theme(pal))
    kwargs.setdefault("highlight", False)
    if "style" not in kwargs and (is_canvas_active() or kwargs.get("force_terminal")):
        kwargs["style"] = f"{pal.fg} on {pal.bg}"
    if "color_system" not in kwargs:
        kwargs["color_system"] = "truecolor"
    return Console(**kwargs)


def build_pt_canvas_style_dict(polarity: str | None = None) -> dict[str, str]:
    """Full-canvas prompt_toolkit style dict with explicit pure #000000/#FFFFFF ground on every class."""
    pal = get_canvas_palette(polarity)
    bg = f"bg:{pal.bg}"
    subtle = f"bg:{pal.bg_subtle}"
    inv = f"bg:{pal.peak} {pal.bg}"
    return {
        "": f"{bg} {pal.fg}",
        "input-area": f"{bg} {pal.fg}",
        "placeholder": f"{bg} {pal.fg_muted} italic",
        "prompt": f"{bg} {pal.peak} bold",
        "prompt-working": f"{bg} {pal.fg_muted} italic",
        "hint": f"{bg} {pal.fg_muted} italic",
        "input-rule": f"{bg} {pal.border}",
        "image-badge": f"{subtle} {pal.fg_secondary} bold",
        "status-bar": f"{bg} {pal.fg_secondary}",
        "status-bar-strong": f"{bg} {pal.peak} bold",
        "status-bar-dim": f"{bg} {pal.fg_muted}",
        "status-bar-good": f"{bg} {pal.fg} bold",
        "status-bar-warn": f"{bg} {pal.fg_secondary} bold",
        "status-bar-bad": f"{bg} {pal.fg} bold",
        "status-bar-critical": f"{inv} bold",
        "status-bar-yolo": f"{inv} bold",
        "status-bar-session-title": f"{inv} bold",
        "subagent-dock": f"{bg} {pal.fg}",
        "subagent-dock.heading": f"{bg} {pal.peak} bold",
        "subagent-dock.selected": f"{inv} bold",
        "completion-menu": f"{subtle} {pal.fg}",
        "completion-menu.completion": f"{subtle} {pal.fg}",
        "completion-menu.completion.current": f"{inv} bold",
        "completion-menu.meta.completion": f"{subtle} {pal.fg_muted}",
        "completion-menu.meta.completion.current": f"{inv}",
        "clarify-border": f"{bg} {pal.border}",
        "clarify-title": f"{bg} {pal.peak} bold",
        "clarify-question": f"{bg} {pal.fg} bold",
        "clarify-choice": f"{bg} {pal.fg_muted}",
        "clarify-selected": f"{inv} bold",
        "clarify-active-other": f"{bg} {pal.peak} italic",
        "clarify-answer": f"{bg} {pal.fg}",
        "clarify-countdown": f"{bg} {pal.fg_muted}",
        "sudo-prompt": f"{inv} bold",
        "sudo-border": f"{bg} {pal.border}",
        "sudo-title": f"{inv} bold",
        "sudo-text": f"{bg} {pal.fg}",
        "approval-border": f"{bg} {pal.border}",
        "approval-title": f"{inv} bold",
        "approval-desc": f"{bg} {pal.fg} bold",
        "approval-cmd": f"{bg} {pal.fg_muted} italic",
        "approval-choice": f"{bg} {pal.fg_muted}",
        "approval-selected": f"{inv} bold",
        "voice-prompt": f"{bg} {pal.fg_secondary}",
        "voice-recording": f"{inv} bold",
        "voice-processing": f"{bg} {pal.fg_secondary} italic",
        "voice-status": f"{subtle} {pal.fg_secondary}",
        "voice-status-recording": f"{inv} bold",
    }


class _CanvasOutputProxy:
    """Wrap a prompt_toolkit Output so resets and erases preserve the pure monochrome canvas ground."""

    def __init__(self, inner: Any):
        self._inner = inner

    def _sgr(self) -> tuple[str, str]:
        return canvas_sgr()

    def set_attributes(self, attrs: Any, color_depth: Any) -> None:
        if is_canvas_active():
            pal = get_canvas_palette()
            from prompt_toolkit.output import ColorDepth
            color_depth = ColorDepth.DEPTH_24_BIT
            bg = (attrs.bgcolor or "").upper()
            fg = (attrs.color or "").upper()
            if bg == pal.peak[1:]:
                bg, fg = pal.peak, pal.bg
            else:
                bg = pal.bg if bg in ("", "DEFAULT", pal.bg[1:]) else pal.bg_subtle
                fg = _foreground(_hex_to_rgb(fg), pal) if re.fullmatch("[0-9A-F]{6}", fg) else pal.fg
            attrs = attrs._replace(bgcolor=bg[1:], color=fg[1:])
        self._inner.set_attributes(attrs, color_depth)

    def reset_attributes(self) -> None:
        if is_canvas_active():
            bg_ansi, fg_ansi = self._sgr()
            self._inner.write_raw(f"\x1b[0m{bg_ansi}{fg_ansi}")
        else:
            self._inner.reset_attributes()

    def erase_end_of_line(self) -> None:
        if is_canvas_active():
            bg_ansi, _ = self._sgr()
            self._inner.write_raw(f"{bg_ansi}\x1b[K")
        else:
            self._inner.erase_end_of_line()

    def erase_down(self) -> None:
        if is_canvas_active():
            bg_ansi, _ = self._sgr()
            self._inner.write_raw(f"{bg_ansi}\x1b[J")
        else:
            self._inner.erase_down()

    def erase_screen(self) -> None:
        if is_canvas_active():
            bg_ansi, fg_ansi = self._sgr()
            self._inner.write_raw(f"{bg_ansi}{fg_ansi}\x1b[2J")
        else:
            self._inner.erase_screen()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def wrap_pt_output_for_canvas(output: Any) -> Any:
    """Wrap *output* once so prompt_toolkit erases/resets never drop back to host terminal gray."""
    if output is None or isinstance(output, _CanvasOutputProxy):
        return output
    return _CanvasOutputProxy(output)
