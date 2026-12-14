"""Regression tests for hgnull monochrome PTY lifecycle, server boundary, and offline browser harness."""

from __future__ import annotations

import os
import pty
import re
import select
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from hermes_cli import web_server
from hermes_cli.monochrome_canvas import DARK_CANVAS, LIGHT_CANVAS, paint_canvas_text
from hermes_cli.web_routers import webapp as webapp_router
from hermes_cli.web_server_session_token import resolve_session_token

REPO_ROOT = Path(__file__).resolve().parents[2]
_SGR_RE = re.compile(rb"\x1b\[([0-9;:]*)m")


def _find_chromatic_sgr_leaks(data: bytes) -> list[str]:
    leaks: list[str] = []
    for match in _SGR_RE.finditer(data):
        params = match.group(1).decode("ascii", "replace")
        if not params or params == "0":
            continue
        parts = params.split(";")
        i = 0
        while i < len(parts):
            tok = parts[i]
            if not tok:
                i += 1
                continue
            if ":" in tok:
                sub = tok.split(":")
                head = int(sub[0]) if sub[0].isdigit() else -1
                if head in (38, 48, 58) and len(sub) >= 3:
                    mode = sub[1]
                    if mode == "2" and len(sub) >= 5:
                        rgb_slice = sub[3:6] if len(sub) >= 6 else sub[2:5]
                        r, g, b = int(rgb_slice[0]), int(rgb_slice[1]), int(rgb_slice[2])
                        if not (r == g == b):
                            leaks.append(f"colon_rgb({r},{g},{b})")
                    elif mode == "5":
                        n = int(sub[2])
                        if n not in (16, 231) and not (232 <= n <= 255):
                            leaks.append(f"colon_ansi256:{n}")
                i += 1
                continue
            code = int(tok) if tok.isdigit() else -1
            if 30 <= code <= 37 or 90 <= code <= 97 or 40 <= code <= 47 or 100 <= code <= 107:
                leaks.append(f"ansi16:{code}")
                i += 1
            elif code in (38, 48):
                if i + 1 < len(parts) and parts[i + 1] == "2" and i + 4 < len(parts):
                    r, g, b = int(parts[i + 2]), int(parts[i + 3]), int(parts[i + 4])
                    if not (r == g == b):
                        leaks.append(f"rgb({r},{g},{b})")
                    i += 5
                elif i + 1 < len(parts) and parts[i + 1] == "5" and i + 2 < len(parts):
                    n = int(parts[i + 2])
                    if n not in (16, 231) and not (232 <= n <= 255):
                        leaks.append(f"ansi256:{n}")
                    i += 3
                else:
                    i += 1
            else:
                i += 1
    return leaks


def _run_python_in_pty(script: str, *, sig: int | None = None, group: bool = False) -> tuple[int, bytes]:
    master, slave = pty.openpty()
    attrs = termios.tcgetattr(slave)
    attrs[3] = attrs[3] & ~termios.ECHO
    termios.tcsetattr(slave, termios.TCSANOW, attrs)

    env = os.environ.copy()
    env.pop("TMUX", None)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["PYTHONPATH"] = str(REPO_ROOT)

    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        close_fds=True,
        preexec_fn=os.setsid,
    )
    os.close(slave)

    out = bytearray()
    sent_sig = False
    deadline = time.monotonic() + (20.0 if sig is not None else 5.0)
    try:
        while time.monotonic() < deadline:
            r, _, _ = select.select([master], [], [], 0.05)
            if r:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                out.extend(chunk)
            if sig is not None and not sent_sig and b"READY" in out:
                (os.killpg if group else os.kill)(proc.pid, sig)
                sent_sig = True
                deadline = time.monotonic() + 5.0
            if proc.poll() is not None:
                while select.select([master], [], [], 0.05)[0]:
                    try:
                        tail = os.read(master, 4096)
                    except OSError:
                        break
                    if not tail:
                        break
                    out.extend(tail)
                break
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)
    return proc.wait(timeout=2), bytes(out)


class TestMonochromeCanvasPtyAndBoundary(unittest.TestCase):
    def test_monochrome_canvas_restores_osc_and_mode2031_on_signals(self) -> None:
        script = (
            "import sys, time; "
            "from hermes_cli.monochrome_canvas import enter_canvas; "
            "enter_canvas(polarity='dark'); "
            "sys.stdout.write('READY\\n'); sys.stdout.flush(); "
            "time.sleep(5)"
        )
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sig=sig):
                _rc, out = _run_python_in_pty(script, sig=sig)
                self.assertIn(b"\x1b[?2031h", out)
                self.assertIn(b"\x1b]11;#000000\x07", out)
                self.assertIn(b"\x1b]111\x07", out)
                self.assertIn(b"\x1b]110\x07", out)
                self.assertIn(b"\x1b]112\x07", out)
                self.assertIn(b"\x1b[0 q", out)
                self.assertIn(b"\x1b[?2031l", out)

    def test_supervisor_waits_for_terminal_reset_on_parent_and_group_signals(self) -> None:
        child = (
            "from hermes_cli.monochrome_canvas import enter_canvas; import time, signal; "
            "signal.signal(signal.SIGINT, signal.SIG_DFL); "
            "enter_canvas(polarity='dark'); print('READY', flush=True); time.sleep(20)"
        )
        script = (
            "import os, sys; from pathlib import Path; "
            "from hermes_cli.main_tui_launch import _wait_for_tui; "
            f"sys.exit(_wait_for_tui([sys.executable, '-c', {child!r}], Path.cwd(), os.environ.copy()))"
        )
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            for group in (False, True):
                with self.subTest(sig=sig, group=group):
                    code, out = _run_python_in_pty(script, sig=sig, group=group)
                    self.assertEqual(code, 128 + sig)
                    self.assertIn(b"READY", out)
                    for reset in (b"\x1b]111\x07", b"\x1b]110\x07", b"\x1b]112\x07"):
                        self.assertIn(reset, out.partition(b"READY")[2])

    def test_split_appearance_reports_preserve_typing_and_paste(self) -> None:
        from hermes_cli.monochrome_canvas import _AppearanceParser
        from prompt_toolkit.input.vt100_parser import Vt100Parser

        keys, reports = [], []
        parser = _AppearanceParser(Vt100Parser(keys.append), lambda *args: reports.append(args))
        parser.feed("a\x1b[?99")
        parser.feed("7;2nb\x1b]11;rgb:00")
        parser.feed("00/0000/0000\x1b")
        parser.feed("\\c")
        parser.feed("\x1b[200~\x1b[?997;1n\x1b[201~")
        parser.flush()
        self.assertEqual(reports, [("mode", "light"), ("osc", "dark")])
        self.assertEqual("".join(k.data for k in keys), "abc\x1b[?997;1n")

    def test_monochrome_canvas_inline_mode_omits_global_osc11(self) -> None:
        script = (
            "from hermes_cli.monochrome_canvas import enter_canvas, exit_canvas; "
            "enter_canvas(polarity='dark', inline=True); "
            "print('inline-cell'); "
            "exit_canvas()"
        )
        rc, out = _run_python_in_pty(script)
        self.assertEqual(rc, 0)
        self.assertNotIn(b"\x1b]11;#", out)
        self.assertIn(b"\x1b[48;2;0;0;0m", out)
        self.assertIn(b"\x1b[?2031l", out)

    def test_paint_canvas_text_neutralizes_standard_16_256_and_rgb_escapes(self) -> None:
        sample = (
            "\x1b[31m-removed\x1b[0m\n"
            "\x1b[32m+added\x1b[0m\n"
            "\x1b[38;5;196mhot256\x1b[0m \x1b[48;2;20;80;200mrgb-bg\x1b[0m"
        )
        for pal in (DARK_CANVAS, LIGHT_CANVAS):
            painted = paint_canvas_text(sample, palette=pal, truecolor=True).encode("utf-8")
            self.assertEqual(_find_chromatic_sgr_leaks(painted), [])

    def test_paint_canvas_text_neutralizes_colon_separated_sgr_sequences(self) -> None:
        sample = (
            "\x1b[38:2::255:0:0mcolon_rgb\x1b[0m "
            "\x1b[48:2:0:120:240mcolon_bg\x1b[0m "
            "\x1b[38:2:255:0:0mshort_colon\x1b[0m "
            "\x1b[38:5:196mcolon_256\x1b[0m "
            "\x1b[4:3mcurly_underline\x1b[0m"
        )
        for pal in (DARK_CANVAS, LIGHT_CANVAS):
            for tc in (True, False):
                painted = paint_canvas_text(sample, palette=pal, truecolor=tc)
                self.assertNotIn("255:0:0", painted)
                self.assertNotIn("0:120:240", painted)
                self.assertIn("\x1b[4:3m", painted)
                self.assertEqual(_find_chromatic_sgr_leaks(painted.encode("utf-8")), [])

    def test_non_monochrome_skin_preserves_palette_in_tui_style_and_console(self) -> None:
        from hermes_cli.cli_render import ChatConsole
        from hermes_cli.cli_tui_mixin import CLITuiMixin
        from hermes_cli.skin_engine import get_active_skin_name, set_active_skin

        prev = get_active_skin_name()
        try:
            set_active_skin("slate")
            dummy = type("DummyTui", (CLITuiMixin,), {})()
            dummy._tui_set_base_style()
            styles = dummy._build_tui_style_dict()
            self.assertIn("#7EB8F6", styles.get("status-bar-strong", ""))
            self.assertIn("#4169e1", styles.get("input-rule", ""))
            self.assertFalse(ChatConsole()._mono)

            set_active_skin("default")
            dummy._tui_set_base_style()
            mono_styles = dummy._build_tui_style_dict()
            self.assertIn("#FFFFFF", mono_styles.get("prompt", ""))
            self.assertTrue(ChatConsole()._mono)
        finally:
            set_active_skin(prev)

    def test_hgnull_home_precedence_and_512bit_session_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            poisoned = tmp_path / "poisoned_hermes"
            isolated = tmp_path / "isolated_hgnull"
            poisoned.mkdir()
            isolated.mkdir()
            (poisoned / "config.yaml").write_text("model: poisoned\n", encoding="utf-8")

            with patch.dict(os.environ, {"HERMES_HOME": str(poisoned), "HGNULL_HOME": str(isolated)}):
                import hermes_constants

                self.assertEqual(Path(hermes_constants.get_hermes_home()).resolve(), isolated.resolve())

            env_clean = {
                k: v
                for k, v in os.environ.items()
                if k not in ("HGNULL_DASHBOARD_SESSION_TOKEN", "HERMES_DASHBOARD_SESSION_TOKEN")
            }
            with patch.dict(os.environ, env_clean, clear=True):
                token = resolve_session_token()
                self.assertGreaterEqual(len(token), 85)

    def test_web_server_boundary_cookie_flags_and_ws_guards(self) -> None:
        with (
            patch.object(web_server.app.state, "bound_host", "127.0.0.1", create=True),
            patch.object(web_server.app.state, "bound_port", 9119, create=True),
            patch.object(web_server.app.state, "trusted_public_hosts", frozenset(), create=True),
            patch.object(web_server.app.state, "trusted_public_origins", frozenset(), create=True),
            patch.object(web_server.app.state, "auth_required", False, create=True),
            patch.object(web_server.app.state, "ui_surface", "webapp", create=True),
            patch.object(web_server.app.state, "private_launch", True, create=True),
            patch.object(web_server.app.state, "webapp_window_tickets", {}, create=True),
        ):
            client = TestClient(web_server.app, base_url="http://127.0.0.1:9119")

            self.assertEqual(client.get("/api/status", headers={"Host": "evil.com"}).status_code, 400)
            self.assertEqual(
                client.get("/api/status", headers={"Host": "evil.com", "Origin": "http://evil.com"}).status_code,
                400,
            )
            self.assertEqual(
                client.get(
                    "/api/status",
                    headers={"Host": "127.0.0.1:9119", "Sec-Fetch-Site": "cross-site"},
                ).status_code,
                403,
            )

            for path in (
                f"/api/ws?token={web_server._SESSION_TOKEN}",
                f"/api/pty?token={web_server._SESSION_TOKEN}",
            ):
                for bad_headers in (
                    {"Host": "evil.com"},
                    {"Host": "127.0.0.1:9119", "Origin": "http://evil.com"},
                    {"Host": "127.0.0.1:9119", "Origin": "http://127.0.0.1:9999"},
                    {"Host": "127.0.0.1:9119", "Sec-Fetch-Site": "cross-site"},
                ):
                    with self.assertRaises(Exception):
                        with client.websocket_connect(path, headers=bad_headers):
                            pass

            ticket = webapp_router.mint_printed_launch_ticket(web_server.app.state)
            first = client.post(
                "/webapp/window-session",
                headers={
                    "Host": "127.0.0.1:9119",
                    "Origin": "http://127.0.0.1:9119",
                    "Sec-Fetch-Site": "same-origin",
                    "X-Hermes-Window-Ticket": ticket,
                },
            )
            self.assertEqual(first.status_code, 200)
            set_cookie = first.headers.get("set-cookie", "").lower()
            self.assertIn("httponly", set_cookie)
            self.assertIn("samesite=strict", set_cookie)

            replay = client.post(
                "/webapp/window-session",
                headers={
                    "Host": "127.0.0.1:9119",
                    "Origin": "http://127.0.0.1:9119",
                    "Sec-Fetch-Site": "same-origin",
                    "X-Hermes-Window-Ticket": ticket,
                },
            )
            self.assertEqual(replay.status_code, 403)

    def test_browser_harness_gnull_fails_closed_offline(self) -> None:
        harness_root = str(REPO_ROOT / "packages" / "browser-harness-gnull")
        if harness_root not in sys.path:
            sys.path.insert(0, harness_root)
        from browser_harness import admin, auth, telemetry

        self.assertFalse(telemetry.is_enabled())
        self.assertEqual(auth.get_browser_use_api_key(), "")
        self.assertFalse(auth.auth_status()["authenticated"])
        with self.assertRaises(auth.AuthError):
            auth.start_browser_auth()
        with self.assertRaises(auth.CloudAuthRequired):
            admin.list_cloud_profiles()
