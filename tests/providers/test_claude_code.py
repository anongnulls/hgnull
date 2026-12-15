"""Offline external-process tests. Only the synthetic executable below ever runs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


_TOOL = {"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}
_CALL = {"id": "test1", "type": "function", "function": {"name": "lookup", "arguments": '{"key":"abc"}'}}
_BLOCK = "<tool_call>" + json.dumps(_CALL) + "</tool_call>"


@unittest.skipUnless(os.name == "posix", "Synthetic CLI uses a POSIX executable script")
class ClaudeCodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "example client"
        env = patch.dict(os.environ, {
            "HOME": str(self.root), "USER": "example", "HGNULL_HOME": str(self.root / "app"),
            "HGNULL_CLAUDE_CODE_PATH": str(self.bin), "PATH": os.defpath,
            "UNRELATED_VARIABLE": "synthetic", "HGNULL_STRICT_EGRESS": "0",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        from providers import get_provider_profile

        self.profile = get_provider_profile("claude-code")
        self.assertIsNotNone(self.profile)
        self.install('raise SystemExit("unexpected run")')

    def install(self, body):
        self.bin.write_text(f"#!{sys.executable}\nimport sys, os, json\n{body}\n", encoding="utf-8")
        self.bin.chmod(0o700)

    def test_listing_and_routing_need_no_native_login_or_launch(self):
        from agent.turn_failure_copy import relogin_command_hint
        from hermes_cli.auth import get_external_process_provider_status, resolve_provider
        from hermes_cli.inventory import _filter_explicit_provider_rows
        from hermes_cli.models import normalize_provider, provider_model_ids
        from hermes_cli.runtime_provider import resolve_runtime_provider
        from hermes_cli.web_routers.oauth import _build_oauth_catalog
        from hermes_cli.web_server_oauth import _external_process_cli_command
        from types import SimpleNamespace

        with patch("subprocess.Popen", side_effect=AssertionError("unexpected launch")) as spawn:
            self.assertEqual(normalize_provider("claude-code"), "claude-code")
            self.assertEqual(resolve_provider("claude-code"), "claude-code")
            self.assertEqual(provider_model_ids("claude-code"), ["sonnet", "opus", "haiku", "fable"])
            self.assertEqual(self.profile.login_args, ())
            self.assertIn("hgnull auth add claude-code", self.profile.missing_credentials_hint())
            self.assertTrue(relogin_command_hint("claude-code").startswith("hgnull auth add claude-code"))
            cards = [c for c in _build_oauth_catalog() if c["id"] == "claude-code"]
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]["flow"], "external")
            login = _external_process_cli_command("claude-code", cards[0]["cli_command"])
            self.assertEqual(login, "hgnull auth add claude-code")
            self.assertTrue(cards[0]["status_fn"]()["configured"])
            self.assertFalse(cards[0]["status_fn"]()["logged_in"])
            self.assertFalse(get_external_process_provider_status("claude-code")["auth_verified"])
            self.assertFalse(get_external_process_provider_status("claude-code")["logged_in"])
            rows = [{"slug": "claude-code"}]
            self.assertEqual(_filter_explicit_provider_rows(rows, SimpleNamespace(current_provider="")), rows)
            with patch("agent.credential_pool.load_pool", side_effect=AssertionError("unexpected login pool")) as pool:
                runtime = resolve_runtime_provider(requested="claude-code", target_model="sonnet")
                pool.assert_not_called()
            self.assertEqual((runtime["source"], runtime["base_url"]), ("process", "process://claude-code"))
            self.assertEqual(runtime["command"], str(self.bin))
            spawn.assert_not_called()

    def test_only_explicit_selection_can_start_a_local_client(self):
        from hermes_cli.gateway_chat_startup import ensure_launch_provider, explicit_process_provider
        from hermes_cli.models import detect_provider_for_model
        from types import SimpleNamespace

        args = SimpleNamespace(provider="claude-code")
        self.assertTrue(explicit_process_provider(args))
        self.assertTrue(ensure_launch_provider(args))
        self.assertFalse(explicit_process_provider(SimpleNamespace(provider="auto")))
        for alias in self.profile.static_models:
            match = detect_provider_for_model(alias, "auto")
            self.assertTrue(match is None or match[0] != "claude-code")
        self.assertEqual(detect_provider_for_model("claude-code", "auto"), ("claude-code", "sonnet"))

    def test_missing_executable_does_not_search_other_profiles(self):
        from hermes_cli.auth import AuthError, resolve_external_process_provider_credentials

        home_bin = self.root / ".local" / "bin"
        home_bin.mkdir(parents=True)
        self.bin.rename(home_bin / "claude")
        os.environ.pop("HGNULL_CLAUDE_CODE_PATH")
        os.environ["PATH"] = str(self.root / "empty")
        self.assertFalse(self.profile.account_status()["configured"])
        with self.assertRaises(AuthError):
            resolve_external_process_provider_credentials("claude-code")
        with self.assertRaisesRegex(RuntimeError, "Install Claude Code"):
            self.profile.create_client()
        os.environ["PATH"] = str(home_bin)
        self.assertTrue(self.profile.account_status()["configured"])

    def test_tool_and_resume_use_only_projected_history_on_stdin(self):
        from agent.agent_runtime_helpers import _provider_supplied_client
        from hermes_cli.runtime_provider import resolve_runtime_provider
        from types import SimpleNamespace

        self.install(f"""
args = sys.argv[1:]
assert args[-2:] == ["--model", "sonnet"]
assert all(flag in args for flag in (
    "--print", "--no-session-persistence", "--safe-mode", "--restricted", "--strict-mcp-config",
    "--disable-slash-commands"))
assert args[args.index("--output-format") + 1] == "json"
assert args[args.index("--tools") + 1] == ""
assert args[args.index("--disallowedTools") + 1] == "mcp__*"
assert "test task" not in repr(args) and "--resume" not in args
assert "UNRELATED_VARIABLE" not in os.environ
expected_provider_root = os.path.join({str(self.root / "app")!r}, "providers", "claude")
assert os.environ["CLAUDE_CONFIG_DIR"] == expected_provider_root
assert os.environ["HOME"] == os.path.join(expected_provider_root, "home")
assert os.environ["XDG_CONFIG_HOME"] == os.path.join(expected_provider_root, "xdg", "config")
assert os.environ["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
assert os.environ["DISABLE_TELEMETRY"] == "1"
assert os.environ["DISABLE_ERROR_REPORTING"] == "1"
assert os.environ["DISABLE_AUTOUPDATER"] == "1"
assert os.environ["DO_NOT_TRACK"] == "1"
if sys.platform == "darwin":
    assert os.environ["USER"] == "example"
else:
    assert "USER" not in os.environ
assert not os.listdir()
prompt = sys.stdin.read()
assert "test task" in prompt and "lookup" in prompt
assert "excluded metadata" not in prompt
rows = json.loads(prompt.split("\\n\\n")[-1])
if rows[-1]["role"] == "tool":
    assert rows[-2]["tool_calls"][0]["function"]["name"] == "lookup"
    assert rows[-1]["tool_call_id"] == rows[-2]["tool_calls"][0]["id"]
    result = rows[-1]["content"]
else:
    result = {_BLOCK!r}
print(json.dumps(dict(type="result", subtype="success", is_error=False, result=result,
                      usage=dict(input_tokens=8, cache_read_input_tokens=2, output_tokens=3))))
""")
        runtime = resolve_runtime_provider(requested="claude-code", target_model="sonnet")
        agent = SimpleNamespace(provider="claude-code")
        history = [{"role": "user", "content": "test task", "metadata": "excluded metadata"}]

        def send():
            client = _provider_supplied_client(agent, runtime)
            self.addCleanup(client.close)
            return client.chat.completions.create(model="claude-code/sonnet", messages=history, tools=[_TOOL])

        result = send()
        self.assertEqual(result.usage.total_tokens, 13)
        self.assertEqual(result.choices[0].finish_reason, "tool_calls")
        call, = result.choices[0].message.tool_calls
        self.assertEqual((call.id, call.function.name, json.loads(call.function.arguments)), ("test1", "lookup", {"key": "abc"}))
        history.extend([
            {"role": "assistant", "tool_calls": [_CALL], "reasoning": "excluded metadata"},
            {"role": "tool", "content": "test result", "tool_call_id": "test1"},
        ])
        self.assertEqual(send().choices[0].message.content, "test result")
        self.assertEqual(list((self.root / "app" / "run").iterdir()), [])

    def test_only_requested_tools_can_run(self):
        client = self.profile.create_client()
        self.addCleanup(client.close)
        for text, choice in ((_BLOCK, "none"), ("An example: " + _BLOCK, "auto"), (json.dumps(_CALL), "auto")):
            with patch.object(client, "_run_print", return_value={"result": text}):
                message = client.chat.completions.create(tools=[_TOOL], tool_choice=choice).choices[0].message
                self.assertEqual(message.content, text)
                self.assertFalse(message.tool_calls)
        with patch.object(client, "_run_print", return_value={"result": _BLOCK.replace("lookup", "other")}):
            with self.assertRaisesRegex(ValueError, "unavailable tool"):
                client.chat.completions.create(tools=[_TOOL])

    def test_strict_mode_and_invalid_model_refuse_before_launch(self):
        client = self.profile.create_client()
        self.addCleanup(client.close)
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected launch")) as spawn:
            with self.assertRaises(ValueError):
                client.chat.completions.create(model="--help")
            with patch.dict(os.environ, HGNULL_STRICT_EGRESS="yes"):
                with self.assertRaisesRegex(PermissionError, "ERR_HGNULL_EGRESS_BLOCKED"):
                    client.chat.completions.create()
            spawn.assert_not_called()

    def test_failed_or_stalled_cli_does_not_expose_diagnostics_or_leak_children(self):
        from agent.error_classifier import classify_api_error

        client = self.profile.create_client()
        self.addCleanup(client.close)
        for body in ('print("diagnostic")', 'print("diagnostic", file=sys.stderr)\nsys.exit(1)',
                     'print(json.dumps(dict(type="result", is_error=True, result="diagnostic")))'):
            self.install(body)
            with self.assertRaises(RuntimeError) as error:
                client.chat.completions.create()
            self.assertNotIn("diagnostic", str(error.exception))
            self.assertFalse(classify_api_error(error.exception, provider="claude-code").retryable)
        self.install("import time\ntime.sleep(10)")
        with self.assertRaises(TimeoutError):
            client.chat.completions.create(timeout=0.1)
        self.assertFalse(client._active_processes)

    def test_auth_handler_runs_isolated_cli_for_add_status_logout_and_handles_refresh(self):
        import io

        capture = self.root / "auth-capture.json"
        self.install(f"""
open({str(capture)!r}, "w", encoding="utf-8").write(json.dumps({{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "env": dict(os.environ),
}}))
""")
        expected_root = (self.root / "app" / "providers" / "claude").resolve()
        expected_home = (expected_root / "home").resolve()

        for action, expected_subcmd in (
            ("add", "login"),
            ("login", "login"),
            ("status", "status"),
            ("logout", "logout"),
            ("disconnect", "logout"),
        ):
            with self.subTest(action=action):
                if capture.exists():
                    capture.unlink()
                self.assertTrue(self.profile.auth_handler(action, None))
                recorded = json.loads(capture.read_text(encoding="utf-8"))
                self.assertEqual(recorded["argv"], ["auth", expected_subcmd])
                self.assertEqual(Path(recorded["cwd"]).resolve(), expected_home)
                child_env = recorded["env"]
                self.assertEqual(Path(child_env["CLAUDE_CONFIG_DIR"]).resolve(), expected_root)
                self.assertEqual(Path(child_env["HOME"]).resolve(), expected_home)
                self.assertEqual(
                    Path(child_env["XDG_CONFIG_HOME"]).resolve(),
                    (expected_root / "xdg" / "config").resolve(),
                )
                self.assertEqual(child_env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
                self.assertEqual(child_env["DISABLE_TELEMETRY"], "1")
                self.assertEqual(child_env["DISABLE_ERROR_REPORTING"], "1")
                self.assertEqual(child_env["DISABLE_AUTOUPDATER"], "1")
                self.assertEqual(child_env["DO_NOT_TRACK"], "1")
                self.assertNotIn("UNRELATED_VARIABLE", child_env)
                if sys.platform == "darwin":
                    self.assertEqual(child_env.get("USER"), "example")
                    self.assertTrue((expected_home / "Library" / "Keychains" / "isolated.keychain-db").is_file())
                    self.assertTrue((expected_home / "Library" / "Keychains" / ".keychain-pass").is_file())
                    self.assertTrue((expected_home / "Library" / "Preferences" / "com.apple.security.plist").is_file())
                else:
                    self.assertNotIn("USER", child_env)

        # Refresh never launches the external CLI.
        self.install('raise SystemExit("unexpected refresh launch")')
        stdout = io.StringIO()
        with patch("sys.stdout", stdout), patch("subprocess.run", side_effect=AssertionError("unexpected run")):
            self.assertTrue(self.profile.auth_handler("refresh", None))
        self.assertIn("automatically", stdout.getvalue())

    def test_auth_handler_strict_egress_missing_binary_and_nonzero_exit(self):
        from hermes_cli.auth_plugin_providers import dispatch_plugin_auth

        with patch("subprocess.run", side_effect=AssertionError("unexpected run")):
            with patch.dict(os.environ, HGNULL_STRICT_EGRESS="1"):
                for action in ("add", "login", "status", "logout", "disconnect"):
                    with self.subTest(strict_action=action):
                        with self.assertRaisesRegex(PermissionError, "ERR_HGNULL_EGRESS_BLOCKED"):
                            self.profile.auth_handler(action, None)

            with patch.dict(os.environ, {"HGNULL_CLAUDE_CODE_PATH": "", "PATH": str(self.root / "empty")}):
                with self.assertRaises(SystemExit) as missing_exc:
                    self.profile.auth_handler("add", None)
                self.assertIn("Install Claude Code", str(missing_exc.exception))

        self.install("sys.exit(2)")
        with self.assertRaises(SystemExit) as exit_exc:
            dispatch_plugin_auth("add", None, "claude-code")
        self.assertEqual(exit_exc.exception.code, 2)

    def test_auth_handler_rejects_incompatible_flags_before_launch(self):
        from types import SimpleNamespace

        self.install('raise SystemExit("unexpected launch")')
        with patch("subprocess.run", side_effect=AssertionError("unexpected run")):
            for action, bad_args, expected_fragment in (
                ("add", SimpleNamespace(api_key="sk-ant-test"), "--api-key"),
                ("add", SimpleNamespace(auth_type="api-key"), "--type api-key"),
                ("add", SimpleNamespace(auth_type="api_key"), "--type api_key"),
                ("add", SimpleNamespace(no_browser=True), "--no-browser"),
                ("logout", SimpleNamespace(sub="acct-1"), "--sub"),
                ("disconnect", SimpleNamespace(sub="acct-1"), "--sub"),
            ):
                with self.subTest(action=action, expected=expected_fragment):
                    with self.assertRaises(SystemExit) as exc:
                        self.profile.auth_handler(action, bad_args)
                    self.assertIn(expected_fragment, str(exc.exception))

        # `--type oauth` remains accepted (used by generic oauth_relogin_command hints).
        self.install("sys.exit(0)")
        self.assertTrue(self.profile.auth_handler("add", SimpleNamespace(auth_type="oauth")))

    def test_darwin_keychain_failure_fails_closed_for_auth_and_client(self):
        client = self.profile.create_client()
        self.addCleanup(client.close)
        client_mod = sys.modules[type(client).__module__]
        with (
            patch.object(sys, "platform", "darwin"),
            patch("agent.isolation.ensure_isolated_macos_keychain", return_value=False),
            patch.object(client_mod, "ensure_isolated_macos_keychain", return_value=False),
            patch("subprocess.run", side_effect=AssertionError("unexpected auth launch")),
            patch("subprocess.Popen", side_effect=AssertionError("unexpected client launch")),
        ):
            with self.assertRaises(SystemExit) as auth_exc:
                self.profile.auth_handler("add", None)
            self.assertIn("isolated macOS keychain", str(auth_exc.exception))

            with self.assertRaisesRegex(RuntimeError, "isolated macOS keychain"):
                client.chat.completions.create()

    def test_logout_command_dispatches_plugin_and_builtin_without_typeerror(self):
        import argparse
        import io
        from hermes_cli.auth import logout_command

        self.install('print("CLAUDE_LOGOUT_INVOKED")')
        out = io.StringIO()
        with patch("sys.stdout", out):
            logout_command(argparse.Namespace(provider="claude-code"))

        # Built-in provider with no stored auth state must also exit cleanly without TypeError.
        codex_out = io.StringIO()
        with patch("sys.stdout", codex_out):
            logout_command(argparse.Namespace(provider="openai-codex"))
        self.assertIn("No auth state found", codex_out.getvalue())
