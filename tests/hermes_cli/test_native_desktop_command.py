"""Public desktop commands against the macOS source and installed layouts."""

import argparse
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from hermes_cli import main, main_desktop
from hermes_cli.subcommands.gui import build_gui_parser


class NativeDesktopCommandTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.local = self.root / "dist/hgnull.app"
        self.installed = self.root / "App folder/hgnull.app"
        self.web = self.root / "hermes_cli/web_dist"
        self.web.mkdir(parents=True)
        (self.web / "index.html").write_text("<html></html>")
        (self.root / "scripts").mkdir()
        (self.root / "scripts/build-macos-app.mjs").touch()
        env = {"HOME": str(self.root), "HGNULL_APP_INSTALL_DIR": str(self.installed.parent)}
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        stack.enter_context(patch.object(main, "PROJECT_ROOT", self.root))
        stack.enter_context(patch.object(main_desktop.sys, "platform", "darwin"))
        self.lock = stack.enter_context(patch("hermes_cli.desktop_build_lock.DesktopBuildLock"))
        self.run = stack.enter_context(patch.object(main_desktop.subprocess, "run"))
        self.out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.parser = argparse.ArgumentParser(prog="hgnull")
        build_gui_parser(self.parser.add_subparsers(), cmd_gui=main_desktop.cmd_gui)

    def invoke(self, *argv):
        args = self.parser.parse_args(argv)
        args.func(args)

    @staticmethod
    def make_app(target):
        contents = target / "Contents"
        for name in ("Helpers/hgnull", "MacOS/hgnull-app"):
            binary = contents / name
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o755)
        (contents / "Info.plist").touch()

    def test_build_only_builds_local_app_without_launch_even_when_installed(self):
        self.make_app(self.installed)
        self.run.side_effect = lambda *a, **kw: self.make_app(self.local)
        self.invoke("desktop", "--build-only")
        self.run.assert_called_once_with(["just", "build"], cwd=self.root, check=True)
        self.lock.assert_called_once_with(self.root)
        self.lock.return_value.__exit__.assert_called_once()
        self.assertIn(str(self.local), self.out.getvalue())

    def test_verify_only_bypasses_build_and_launch(self):
        self.make_app(self.local)
        self.invoke("gui", "--build-only", "--skip-build")
        self.lock.assert_not_called()
        self.run.assert_not_called()
        self.assertIn(str(self.local), self.out.getvalue())

    def test_failed_build_never_opens_stale_app(self):
        self.make_app(self.installed)
        self.make_app(self.local)
        self.run.side_effect = subprocess.CalledProcessError(1, ["just", "build"])
        with self.assertRaises(SystemExit) as exc:
            self.invoke("gui", "--force-build")
        self.assertEqual(exc.exception.code, 1)
        self.run.assert_called_once_with(["just", "build"], cwd=self.root, check=True)
        self.lock.return_value.__exit__.assert_called_once()

    def test_missing_app_after_build_is_an_error(self):
        self.make_app(self.installed)
        with self.assertRaises(SystemExit):
            self.invoke("gui", "--build-only")
        self.run.assert_called_once_with(["just", "build"], cwd=self.root, check=True)
        self.assertIn("Incomplete app", self.err.getvalue())

    def test_skip_build_checks_executable_helper_and_dashboard(self):
        self.make_app(self.local)
        helper = self.local / "Contents/Helpers/hgnull"
        helper.chmod(0o644)
        with self.assertRaises(SystemExit):
            self.invoke("desktop", "--skip-build")
        helper.chmod(0o755)
        (self.web / "index.html").write_text('<script type="module" src="/assets/missing.js"></script>')
        with self.assertRaises(SystemExit):
            self.invoke("gui", "--skip-build")
        self.lock.assert_not_called()
        self.run.assert_not_called()

    def test_aliases_open_installed_app_and_respect_local_selection(self):
        self.make_app(self.installed)
        self.make_app(self.local)
        for command in ("desktop", "gui"):
            with self.subTest(command=command):
                self.invoke(command)
                self.assertEqual(self.run.call_args.args[0], ["/usr/bin/open", str(self.installed)])
                self.invoke(command, "--source")
                self.assertEqual(self.run.call_args.args[0], ["/usr/bin/open", str(self.local)])
                with patch.dict(os.environ, HGNULL_SKIP_APP_INSTALL="1"):
                    self.invoke(command)
                    self.assertEqual(self.run.call_args.args[0], ["/usr/bin/open", str(self.local)])
        self.assertEqual(self.run.call_count, 6)
        self.lock.assert_not_called()

    def test_missing_installed_copy_opens_local_app(self):
        self.make_app(self.local)
        self.invoke("gui")
        self.assertEqual(self.run.call_args.args[0], ["/usr/bin/open", str(self.local)])
        self.lock.assert_not_called()

    def test_profile_and_project_pass_through_to_fresh_instance(self):
        self.make_app(self.local)
        profile = self.root / "profiles/research"
        with patch.dict(os.environ, HGNULL_HOME=str(profile), HGNULL_STRICT_EGRESS="1"):
            self.invoke("desktop", "--cwd", str(self.web), "--local")
        self.assertEqual(self.run.call_args.args[0], ["/usr/bin/open", "-n", str(self.local)])
        env = self.run.call_args.kwargs["env"]
        self.assertEqual(env["HGNULL_HOME"], str(profile))
        self.assertEqual(env["HGNULL_STRICT_EGRESS"], "1")
        self.assertEqual(env["HGNULL_DESKTOP_CWD"], str(self.web))
        self.assertEqual(env["HGNULL_DESKTOP_PAGE"], "models")

    def test_bad_project_directory_cannot_launch(self):
        self.make_app(self.local)
        with self.assertRaises(SystemExit):
            self.invoke("gui", "--cwd", str(self.root / "missing"))
        self.run.assert_not_called()

    def test_non_macos_points_to_dashboard(self):
        with patch.object(main_desktop.sys, "platform", "linux"), self.assertRaises(SystemExit):
            self.invoke("desktop")
        self.assertIn("hgnull dashboard", self.err.getvalue())
        self.run.assert_not_called()

    def test_conflicting_build_flags_are_rejected(self):
        with self.assertRaises(SystemExit) as exc:
            self.invoke("desktop", "--skip-build", "--force-build")
        self.assertEqual(exc.exception.code, 2)
        self.run.assert_not_called()
