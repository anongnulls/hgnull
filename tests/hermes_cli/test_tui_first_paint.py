"""Exercise the production terminal's first frame and launcher handoff."""

import os
import re
import select
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ENTRY = Path(__file__).resolve().parents[2] / "ui-tui" / "dist" / "entry.js"
NODE = shutil.which("node")
RGB = re.compile(rb"(38|48);2;(\d+);(\d+);(\d+)")
PROBE = b"\x1b[?996n"
PROMPT = "❯".encode()


@unittest.skipUnless(os.name == "posix" and NODE and ENTRY.is_file(), "needs a built TUI, Node and a PTY")
class FirstPaintTest(unittest.TestCase):
    def first_frame(self, reply, *, inline=False):
        import pty
        import termios

        with tempfile.TemporaryDirectory() as home:
            # The synthetic helper never starts a gateway. Keep it running
            # until the renderer exits so we can also check process ownership.
            helper = Path(home) / "pending-bootstrap"
            helper.write_text('#!/bin/sh\n: > "$HOME/started"\nexec sleep 40\n')
            helper.chmod(0o700)
            started = Path(home) / "started"
            env = dict(
                PATH=os.defpath,
                HOME=home,
                HGNULL_HOME=str(Path(home) / "profile"),
                HGNULL_PYTHON=str(helper),
                HGNULL_PYTHON_SRC_ROOT=home,
                HGNULL_TUI_INLINE=str(int(inline)),
                SSH_TTY="fixture",
                TERM="xterm-256color",
                COLORTERM="truecolor",
                LANG="en_US.UTF-8",
            )
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            try:
                termios.tcsetwinsize(slave, (32, 110))
                proc = subprocess.Popen(
                    [NODE, str(ENTRY)], cwd=home, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True
                )
            finally:
                os.close(slave)

            out = bytearray()
            probed = False
            deadline = time.monotonic() + 30
            try:
                while time.monotonic() < deadline:
                    if PROMPT in out and started.exists():
                        break
                    if not select.select([master], [], [], 0.1)[0]:
                        if proc.poll() is not None:
                            break
                        continue
                    try:
                        chunk = os.read(master, 16384)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out.extend(chunk)
                    if not probed and PROBE in out:
                        probed = True
                        if reply:
                            os.write(master, reply)
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                self.assert_group_released(proc.pid)
            self.assertTrue(started.exists(), "the synthetic bootstrap did not start")
            self.assertTrue(probed, "the terminal did not request the current appearance")
            self.assertIn(PROMPT, out, "the terminal did not render a prompt")
            return bytes(out).split(PROMPT, 1)[0]

    def assert_group_released(self, pgid):
        deadline = time.monotonic() + 2
        try:
            while time.monotonic() < deadline:
                os.killpg(pgid, 0)
                time.sleep(0.02)
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            return
        self.fail("the terminal left its pending bootstrap helper running")

    def test_light_reply_precedes_the_first_cell(self):
        for inline in (False, True):
            with self.subTest(inline=inline):
                frame = self.first_frame(b"\x1b[?997;2n", inline=inline)
                self.assertIsNone(RGB.search(frame.split(PROBE, 1)[0]))
                colors = RGB.findall(frame)
                self.assertTrue(colors)
                self.assertEqual(next(int(r) for c, r, _, _ in colors if c == b"48"), 255)
                for role, r, g, b in colors:
                    self.assertEqual(r, g)
                    self.assertEqual(r, b)
                    self.assertIn(int(r), {0, 20, 82, 115} if role == b"38" else {245, 255})
                self.assertNotIn(b"\x1b]11;#000000", frame)

    def test_silent_terminal_still_reaches_a_dark_prompt(self):
        colors = RGB.findall(self.first_frame(None))
        self.assertEqual(next(int(r) for c, r, _, _ in colors if c == b"48"), 0)
        self.assertIn((b"38", b"235", b"235", b"235"), colors)


class ExitSummaryTest(unittest.TestCase):
    def test_setup_without_a_session_does_not_open_history(self):
        from hermes_cli.main_tui_launch import _print_tui_exit_summary

        with tempfile.TemporaryDirectory() as home:
            handoff = Path(home) / "active.json"
            handoff.touch()
            with patch("hermes_cli.main._resolve_last_session") as lookup:
                _print_tui_exit_summary(None, str(handoff))
                lookup.assert_not_called()

    def test_summary_interrupt_leaves_exit_cleanup_in_control(self):
        from hermes_cli.main_tui_launch import _print_tui_exit_summary

        with patch("hermes_cli.chat_launch.print_exit_summary", side_effect=KeyboardInterrupt) as summary:
            _print_tui_exit_summary("attached")
        summary.assert_called_once_with("attached", command="hgnull --tui")
