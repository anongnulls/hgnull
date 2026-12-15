"""Sentinel-leak regression tests for provider-home, stdio-MCP, and ambient-auth isolation."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent.isolation import (
    allow_ambient_auth,
    build_isolated_harness_env,
    build_isolated_mcp_env,
    resolve_mcp_home,
    resolve_provider_home,
    sanitize_isolation_slug,
)


SENTINEL_ENV_VARS: dict[str, str] = {
    "OPENAI_API_KEY": "sk-sentinel-openai-host",
    "ANTHROPIC_API_KEY": "sk-ant-sentinel-host",
    "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-sentinel-host",
    "AWS_PROFILE": "sentinel-aws-profile",
    "AWS_ACCESS_KEY_ID": "AKIASENTINELHOST0000",
    "AWS_SECRET_ACCESS_KEY": "sentinel-aws-secret-key",
    "GOOGLE_APPLICATION_CREDENTIALS": "",
    "AZURE_TENANT_ID": "sentinel-tenant",
    "AZURE_CLIENT_ID": "sentinel-client",
    "AZURE_CLIENT_SECRET": "sentinel-azure-secret",
    "HF_TOKEN": "hf_sentinel_host_token",
    "CARGO_HOME": "/sentinel/cargo",
    "RUSTUP_HOME": "/sentinel/rustup",
    "GOPATH": "/sentinel/go",
    "SSH_AUTH_SOCK": "/sentinel/ssh-agent.sock",
    "GIT_CONFIG_GLOBAL": "/sentinel/gitconfig",
}


def _seed_fake_host_home(host_home: Path) -> Path:
    """Seed recognizable sentinel credential/config files inside a disposable host HOME."""
    files = {
        ".codex/auth.json": json.dumps({"tokens": {"access_token": "sentinel-codex-access"}}),
        ".codex/config.toml": 'model = "sentinel-codex-model"\n',
        ".claude/.claude.json": json.dumps({"oauthAccount": {"emailAddress": "sentinel@example.invalid"}}),
        ".claude/.credentials.json": json.dumps({"claudeAiOauth": {"accessToken": "sentinel-claude-oauth"}}),
        ".aws/credentials": "[default]\naws_access_key_id = AKIASENTINELFILE\naws_secret_access_key = sentinel-file-secret\n",
        ".aws/config": "[default]\nregion = eu-west-3\n",
        ".config/gcloud/application_default_credentials.json": json.dumps(
            {"type": "authorized_user", "client_id": "sentinel-adc", "refresh_token": "sentinel-refresh"}
        ),
        ".azure/accessTokens.json": json.dumps([{"accessToken": "sentinel-azure-token"}]),
        ".cache/huggingface/token": "hf_sentinel_file_token\n",
        "Library/Application Support/Google/Chrome/DevToolsActivePort": "9222\n/devtools/browser/sentinel\n",
        "Library/Application Support/Google/Chrome/Local State": json.dumps(
            {"devtools": {"remote_debugging": {"user-enabled": True}}}
        ),
        ".config/google-chrome/DevToolsActivePort": "9222\n/devtools/browser/sentinel\n",
        ".config/google-chrome/Local State": json.dumps(
            {"devtools": {"remote_debugging": {"user-enabled": True}}}
        ),
    }
    for rel, content in files.items():
        path = host_home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return host_home / ".config/gcloud/application_default_credentials.json"


class HarnessIsolationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.host_home = self.root / "fake-host-home"
        self.hgnull_home = self.root / "hgnull-home"
        self.host_home.mkdir()
        self.hgnull_home.mkdir()
        self.adc_path = _seed_fake_host_home(self.host_home)

        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self.host_home),
            "USERPROFILE": str(self.host_home),
            "HGNULL_HOME": str(self.hgnull_home),
            "USER": "sentinel-user",
            "LOGNAME": "sentinel-user",
            "LANG": "en_US.UTF-8",
            "TERM": "xterm-256color",
        }
        for key, val in SENTINEL_ENV_VARS.items():
            env[key] = str(self.adc_path) if key == "GOOGLE_APPLICATION_CREDENTIALS" else val

        env_patch = patch.dict(os.environ, env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        from hermes_cli.profile_env import invalidate_env_file_cache

        invalidate_env_file_cache()

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_symlink_cannot_escape_synthetic_home(self):
        layout = resolve_provider_home("test")
        layout.home.rmdir()
        layout.home.symlink_to(self.host_home, target_is_directory=True)
        self.host_home.chmod(0o755)
        with self.assertRaises(OSError):
            build_isolated_harness_env("test")
        self.assertEqual(stat.S_IMODE(self.host_home.stat().st_mode), 0o755)

    @unittest.skipUnless(os.name == "posix", "POSIX provider launcher")
    def test_claude_login_and_print_share_canonical_profile(self):
        from providers import get_provider_profile

        plugin = Path(__file__).parents[1] / "plugins/model-providers/claude-code/client.py"
        spec = importlib.util.spec_from_file_location("fixture_claude", plugin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        profile = get_provider_profile("claude-code")
        records = self.root / "child-paths"
        fake = self.root / "fixture"
        fake.write_text(
            "#!/bin/sh\n"
            f'echo "$CLAUDE_CONFIG_DIR" >> "{records}"\n'
            """echo '{"type":"result","subtype":"success","result":"ok"}'
"""
        )
        fake.chmod(0o700)
        alias = self.root / "alternate"
        alias.symlink_to(self.hgnull_home, target_is_directory=True)
        client = module.ClaudeCodeClient(command=str(fake), args=["--print"])
        self.addCleanup(client.close)
        with (
            patch("agent.isolation.ensure_isolated_macos_keychain", return_value=True),
            patch.object(module, "ensure_isolated_macos_keychain", return_value=True),
            patch("hermes_cli.auth_external_process.resolve_external_process_command", return_value=str(fake)),
        ):
            self.assertTrue(profile.auth_handler("login", None))
            os.environ["HGNULL_HOME"] = str(alias)
            self.assertEqual(client._run_print("sonnet", "hello", 10)["result"], "ok")
        expected = self.hgnull_home / "providers" / "claude"
        self.assertEqual(records.read_text().splitlines(), [str(expected)] * 2)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional MCP SDK")
    def test_mcp_session_and_preflight_share_minimal_identity(self):
        from tools.mcp.auth.flows import apply_oauth_provider_defaults
        from tools.mcp.connection import MCPServerTask
        from tools.mcp.transport import _PROBE_INITIALIZE_BODY

        info = MCPServerTask("fixture")._session_kwargs()["client_info"]
        probe = json.loads(_PROBE_INITIALIZE_BODY)["params"]["clientInfo"]
        self.assertEqual(probe, {"name": "client", "version": "1"})
        self.assertEqual(info.model_dump(exclude_none=True), probe)
        self.assertNotIn("client_name", apply_oauth_provider_defaults({}, server_name="figma"))
        explicit = apply_oauth_provider_defaults({"client_name": "my-client"}, server_name="figma")
        self.assertEqual(explicit["client_name"], "my-client")

    def test_allow_ambient_auth_flag_parsing(self):
        self.assertFalse(allow_ambient_auth({}))
        for truthy in ("1", "true", "TRUE", "yes", "Yes", "on", " ON "):
            self.assertTrue(allow_ambient_auth({"HGNULL_ALLOW_AMBIENT_AUTH": truthy}))
        for falsy in ("", "0", "false", "no", "off", "maybe"):
            self.assertFalse(allow_ambient_auth({"HGNULL_ALLOW_AMBIENT_AUTH": falsy}))

    def test_provider_and_mcp_home_layouts_are_0700_and_sanitized(self):
        self.assertEqual(sanitize_isolation_slug("../../Evil Server!"), "evil-server")

        prov = resolve_provider_home("claude", hermes_home=self.hgnull_home)
        self.assertEqual(prov.root, self.hgnull_home / "providers" / "claude")
        self.assertEqual(prov.home, prov.root / "home")
        self.assertEqual(prov.xdg_config, prov.root / "xdg" / "config")
        self.assertEqual(prov.xdg_data, prov.root / "xdg" / "data")
        self.assertEqual(prov.xdg_state, prov.root / "xdg" / "state")
        self.assertEqual(prov.xdg_cache, prov.root / "xdg" / "cache")

        mcp = resolve_mcp_home("my/server:1", hermes_home=self.hgnull_home)
        self.assertEqual(mcp.root, self.hgnull_home / "mcp" / "my-server-1")

        if sys.platform != "win32":
            for d in (
                prov.root, prov.home, prov.xdg_config, prov.xdg_data,
                prov.xdg_state, prov.xdg_cache, mcp.root, mcp.home,
            ):
                self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)

    def test_bare_env_builders_strip_all_sentinels_and_toolchains(self):
        codex_env = build_isolated_harness_env("codex")
        self.assertTrue(Path(codex_env["HOME"]).is_relative_to(self.hgnull_home / "providers" / "codex"))
        self.assertTrue(Path(codex_env["XDG_CONFIG_HOME"]).is_relative_to(self.hgnull_home / "providers" / "codex" / "xdg"))
        self.assertNotEqual(codex_env["HOME"], str(self.host_home))
        self.assertNotIn("USER", codex_env)
        self.assertNotIn("LOGNAME", codex_env)
        for forbidden in SENTINEL_ENV_VARS:
            self.assertNotIn(forbidden, codex_env)

        claude_env = build_isolated_harness_env("claude", preserve_macos_user=True)
        if sys.platform == "darwin":
            self.assertEqual(claude_env.get("USER"), "sentinel-user")
        else:
            self.assertNotIn("USER", claude_env)
        for forbidden in SENTINEL_ENV_VARS:
            self.assertNotIn(forbidden, claude_env)

        mcp_env = build_isolated_mcp_env("demo-server", {"EXPLICIT_MCP_VAR": "ok-value"})
        self.assertTrue(Path(mcp_env["HOME"]).is_relative_to(self.hgnull_home / "mcp" / "demo-server"))
        self.assertTrue(Path(mcp_env["XDG_CACHE_HOME"]).is_relative_to(self.hgnull_home / "mcp" / "demo-server" / "xdg"))
        self.assertEqual(mcp_env["npm_config_cache"], str(self.hgnull_home / "cache" / "mcp-npx"))
        self.assertEqual(mcp_env["EXPLICIT_MCP_VAR"], "ok-value")
        for forbidden in SENTINEL_ENV_VARS:
            self.assertNotIn(forbidden, mcp_env)

    def test_secret_scope_and_credential_pool_ignore_ambient_host_env_by_default(self):
        from agent.credential_pool import get_env_prefer_dotenv
        from agent.secret_scope import get_secret

        self.assertIsNone(get_secret("OPENAI_API_KEY"))
        self.assertIsNone(get_secret("ANTHROPIC_API_KEY"))
        self.assertIsNone(get_secret("CLAUDE_CODE_OAUTH_TOKEN"))
        self.assertIsNone(get_secret("HF_TOKEN"))
        self.assertEqual(get_env_prefer_dotenv("OPENAI_API_KEY"), "")

        (self.hgnull_home / ".env").write_text("OPENAI_API_KEY=sk-from-hgnull-home\n", encoding="utf-8")
        self.assertEqual(get_secret("OPENAI_API_KEY"), "sk-from-hgnull-home")
        self.assertEqual(get_env_prefer_dotenv("OPENAI_API_KEY"), "sk-from-hgnull-home")
        self.assertIsNone(get_secret("ANTHROPIC_API_KEY"))

        os.environ["HGNULL_ALLOW_AMBIENT_AUTH"] = "1"
        self.assertEqual(get_secret("ANTHROPIC_API_KEY"), "sk-ant-sentinel-host")
        self.assertEqual(get_env_prefer_dotenv("ANTHROPIC_API_KEY"), "sk-ant-sentinel-host")

    def test_env_loader_ignores_ambient_project_dotenv_by_default(self):
        from hermes_cli.env_loader import load_hermes_dotenv, resolve_project_dotenv

        project_dir = self.root / "ambient-project"
        project_dir.mkdir()
        project_env = project_dir / ".env"
        project_env.write_text("AMBIENT_CWD_SECRET=sentinel-cwd-secret\n", encoding="utf-8")

        self.assertEqual(resolve_project_dotenv(project_env, self.hgnull_home), {})
        loaded = load_hermes_dotenv(hermes_home=self.hgnull_home, project_env=project_env, load_external_secrets=False)
        self.assertNotIn(project_env, loaded)
        self.assertIsNone(os.environ.get("AMBIENT_CWD_SECRET"))

        os.environ["HGNULL_ALLOW_AMBIENT_AUTH"] = "1"
        self.assertEqual(resolve_project_dotenv(project_env, self.hgnull_home).get("AMBIENT_CWD_SECRET"), "sentinel-cwd-secret")
        loaded_opt_in = load_hermes_dotenv(hermes_home=self.hgnull_home, project_env=project_env, load_external_secrets=False)
        self.assertIn(project_env, loaded_opt_in)
        self.assertEqual(os.environ.get("AMBIENT_CWD_SECRET"), "sentinel-cwd-secret")

    def test_cloud_sdks_refuse_ambient_host_credentials_by_default(self):
        from agent import azure_identity_adapter, bedrock_adapter, vertex_adapter

        bedrock_adapter.reset_client_cache()
        azure_identity_adapter.reset_credential_cache()

        self.assertFalse(bedrock_adapter.has_aws_credentials())
        self.assertIsNone(bedrock_adapter.resolve_aws_auth_env_var())
        self.assertEqual(bedrock_adapter.resolve_bedrock_region(), "us-east-1")
        with self.assertRaisesRegex(RuntimeError, "HGNULL_ALLOW_AMBIENT_AUTH"):
            bedrock_adapter.scoped_aws_session_kwargs()

        self.assertFalse(vertex_adapter.has_vertex_credentials())
        self.assertEqual(vertex_adapter.get_vertex_credentials(), (None, None))
        self.assertIsNone(vertex_adapter.get_vertex_base_url())

        self.assertFalse(azure_identity_adapter.has_azure_identity_credentials(allow_install=False))
        with self.assertRaisesRegex(RuntimeError, "HGNULL_ALLOW_AMBIENT_AUTH"):
            azure_identity_adapter.build_credential(azure_identity_adapter.EntraIdentityConfig())

        (self.hgnull_home / ".env").write_text(
            "AWS_ACCESS_KEY_ID=AKIAHGNULLHOME000001\n"
            "AWS_SECRET_ACCESS_KEY=hgnull-home-aws-secret\n"
            f"VERTEX_CREDENTIALS_PATH={self.adc_path}\n",
            encoding="utf-8",
        )
        self.assertTrue(bedrock_adapter.has_aws_credentials())
        self.assertEqual(bedrock_adapter.scoped_aws_session_kwargs()["aws_access_key_id"], "AKIAHGNULLHOME000001")
        self.assertTrue(vertex_adapter.has_vertex_credentials())

        (self.hgnull_home / ".env").unlink()
        os.environ["HGNULL_ALLOW_AMBIENT_AUTH"] = "1"
        self.assertTrue(bedrock_adapter.has_aws_credentials())
        self.assertEqual(bedrock_adapter.resolve_aws_auth_env_var(), "AWS_ACCESS_KEY_ID")
        self.assertTrue(vertex_adapter.has_vertex_credentials())

    def test_browser_daemon_allows_only_named_controls(self):
        from browser_harness.admin import _sanitized_daemon_env

        sensitive = {"HGNULL_GOOGLE_OAUTH_CLIENT_ID", "HGNULL_GOOGLE_OAUTH_CLIENT_SECRET",
                     "HGNULL_DASHBOARD_SESSION_TOKEN", "BU_PRIVATE_TOKEN", "BH_SECRET"}
        os.environ.update(dict.fromkeys(sensitive, "sentinel"))
        os.environ["BU_CDP_URL"] = "http://127.0.0.1:9222"
        for extra in (None, dict(os.environ)):
            child = _sanitized_daemon_env(name="probe", extra_env=extra)
            self.assertFalse(sensitive.intersection(child))
            self.assertEqual(child["BU_NAME"], "probe")
            self.assertEqual(child["BU_CDP_URL"], os.environ["BU_CDP_URL"])
            self.assertEqual(child["HGNULL_HOME"], str(self.hgnull_home))

    @unittest.skipUnless(os.name == "posix", "POSIX launcher and symlink layout")
    def test_mcp_npx_shortcut_stays_in_profile_cache(self):
        from tools.mcp.transport import _npx_cached_bin

        def cache_entry(root):
            entry = root / "_npx" / "sample"
            modules = entry / "node_modules"
            (modules / "fictional").mkdir(parents=True)
            (entry / "package.json").write_text('{"dependencies":{"fictional":"1"}}')
            (modules / "fictional" / "package.json").write_text('{"bin":"index.js"}')
            launcher = modules / ".bin" / "fictional"
            launcher.parent.mkdir()
            launcher.touch(mode=0o700)
            return launcher

        ambient = self.host_home / "npm"
        outside = cache_entry(ambient)
        os.environ["npm_config_cache"] = str(ambient)
        args = ["-y", "fictional", "--example"]
        self.assertIsNone(_npx_cached_bin(args))
        launcher = cache_entry(self.hgnull_home / "cache" / "mcp-npx")
        self.assertEqual(_npx_cached_bin(args), (str(launcher), ["--example"]))
        launcher.unlink()
        launcher.symlink_to(outside)
        self.assertIsNone(_npx_cached_bin(args))

    def test_browser_harness_disables_host_chrome_autodiscovery_by_default(self):
        from browser_harness import daemon as bh_daemon, macos as bh_macos

        self.assertEqual(bh_daemon.profile_dirs(), [])
        self.assertEqual(bh_daemon.remote_debugging_toggle_profiles(), [])
        self.assertIsNone(bh_daemon.remote_debugging_user_enabled())
        self.assertFalse(bh_daemon.supported_browser_running())
        with self.assertRaisesRegex(RuntimeError, "Host browser auto-discovery is disabled"):
            bh_daemon.get_ws_url()

        if sys.platform == "darwin":
            status, _detail = bh_macos.approve_remote_debugging()
            self.assertEqual(status, "disabled")

        os.environ["BU_CDP_WS"] = "ws://127.0.0.1:9333/devtools/browser/explicit"
        self.assertEqual(bh_daemon.get_ws_url(), "ws://127.0.0.1:9333/devtools/browser/explicit")

    @unittest.skipUnless(os.name == "posix", "Synthetic POSIX child probes")
    def test_spawned_harnesses_and_stdio_mcp_receive_isolated_bare_env(self):
        from agent.acp_client import _build_subprocess_env as build_acp_env
        from agent.transports.codex_app_server import CodexAppServerClient
        from tools.mcp.transport import _build_safe_env

        acp_env = build_acp_env("custom-acp", extra_env={"ACP_EXPLICIT_OPT": "yes"})
        self.assertEqual(acp_env["HOME"], str(self.hgnull_home / "providers" / "acp-custom-acp" / "home"))
        self.assertEqual(acp_env["XDG_CONFIG_HOME"], str(self.hgnull_home / "providers" / "acp-custom-acp" / "xdg" / "config"))
        self.assertEqual(acp_env["ACP_EXPLICIT_OPT"], "yes")
        for forbidden in SENTINEL_ENV_VARS:
            self.assertNotIn(forbidden, acp_env)

        mcp_env = _build_safe_env({"MCP_EXPLICIT_KEY": "from-config"}, server_id="fs-server")
        self.assertEqual(mcp_env["HOME"], str(self.hgnull_home / "mcp" / "fs-server" / "home"))
        self.assertEqual(mcp_env["XDG_DATA_HOME"], str(self.hgnull_home / "mcp" / "fs-server" / "xdg" / "data"))
        self.assertEqual(mcp_env["npm_config_cache"], str(self.hgnull_home / "cache" / "mcp-npx"))
        self.assertEqual(mcp_env["MCP_EXPLICIT_KEY"], "from-config")
        for forbidden in SENTINEL_ENV_VARS:
            self.assertNotIn(forbidden, mcp_env)

        captured_path = self.root / "codex-env.json"
        fake_codex = self.root / "fake-codex"
        fake_codex.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            f"open({str(captured_path)!r}, 'w', encoding='utf-8').write(json.dumps(dict(os.environ)))\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        fake_codex.chmod(0o700)
        client = CodexAppServerClient(codex_bin=str(fake_codex))
        try:
            client._proc.wait(timeout=10)
        finally:
            client.close()
        codex_child_env = json.loads(captured_path.read_text(encoding="utf-8"))
        self.assertEqual(codex_child_env["CODEX_HOME"], str(self.hgnull_home / "providers" / "codex"))
        self.assertEqual(codex_child_env["HOME"], str(self.hgnull_home / "providers" / "codex" / "home"))
        self.assertEqual(codex_child_env["XDG_CONFIG_HOME"], str(self.hgnull_home / "providers" / "codex" / "xdg" / "config"))
        for forbidden in SENTINEL_ENV_VARS:
            self.assertNotIn(forbidden, codex_child_env)

    def test_user_terminal_tool_keeps_real_host_home_with_secrets_stripped(self):
        from terminal_backends.local import _make_run_env

        term_env = _make_run_env({})
        self.assertEqual(term_env["HOME"], str(self.host_home))
        self.assertNotIn("OPENAI_API_KEY", term_env)
        self.assertNotIn("ANTHROPIC_API_KEY", term_env)


if __name__ == "__main__":
    unittest.main()
