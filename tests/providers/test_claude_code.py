"""Offline external-process tests. Only the synthetic executable below ever runs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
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
            cards = [c for c in _build_oauth_catalog() if c["id"] == "claude-code"]
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]["flow"], "external")
            login = _external_process_cli_command("claude-code", cards[0]["cli_command"])
            self.assertEqual(shlex.split(login), [str(self.bin), "auth", "login"])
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
