"""Local Claude Code client. Discovery never starts the CLI or probes its account."""

from __future__ import annotations

from typing import Any

from providers import register_provider
from providers.base import ProviderProfile

_MODELS = ("sonnet", "opus", "haiku", "fable")
_MISSING = "Install Claude Code on PATH or set HGNULL_CLAUDE_CODE_PATH to its executable."
_LOGIN = "Sign in with `hgnull auth add claude-code`, then select Claude Code in `hgnull model`."
_ARGS = (
    "--print", "--output-format", "json", "--no-session-persistence", "--max-turns", "1",
    "--safe-mode", "--restricted", "--no-chrome", "--disable-slash-commands",
    "--strict-mcp-config", "--tools", "", "--disallowedTools", "mcp__*",
)


def _account_status() -> dict[str, Any]:
    from hermes_cli.auth import get_external_process_provider_status

    status = get_external_process_provider_status("claude-code")
    configured = bool(status.get("configured"))
    return {"logged_in": False, "configured": configured, "source": "external_process",
            **({} if configured else {"error": _MISSING})}


_CLAUDE_ENV_DEFAULTS: dict[str, str] = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DO_NOT_TRACK": "1",
}


def _validate_auth_args(action: str, args: Any) -> None:
    if args is None:
        return
    auth_type = str(getattr(args, "auth_type", None) or "").strip().lower()
    if auth_type and auth_type != "oauth":
        raise SystemExit(
            f"Provider 'claude-code' uses Claude Code subscription sign-in and does not accept "
            f"`--type {auth_type}`. Use `hgnull auth add anthropic --type api-key` for an Anthropic API key."
        )
    if getattr(args, "api_key", None):
        raise SystemExit(
            "Provider 'claude-code' does not accept `--api-key`. "
            "Use `hgnull auth add anthropic --type api-key` for an Anthropic API key."
        )
    if str(getattr(args, "sub", None) or "").strip():
        raise SystemExit(
            f"Provider 'claude-code' does not support targeted `{action}` with `--sub`. "
            f"Run `hgnull auth {action} claude-code` without `--sub`."
        )
    if bool(getattr(args, "no_browser", False)):
        raise SystemExit(
            "Provider 'claude-code' delegates browser sign-in to Claude Code and does not support `--no-browser`."
        )


def _auth(action: str, args: Any) -> bool:
    import subprocess
    import sys

    from agent.isolation import (
        build_isolated_harness_env,
        ensure_isolated_macos_keychain,
        resolve_provider_home,
    )
    from hermes_cli.auth_external_process import (
        external_process_command,
        resolve_external_process_command,
    )
    from hgnull_hardening import is_strict_egress_enabled

    normalized = str(action or "").strip().lower()
    if normalized == "refresh":
        print(
            "Claude Code manages token refresh automatically. "
            "Check status with `hgnull auth status claude-code`."
        )
        return True

    subcmd = {
        "add": "login",
        "login": "login",
        "status": "status",
        "logout": "logout",
        "disconnect": "logout",
    }.get(normalized)
    if subcmd is None:
        return False

    _validate_auth_args(normalized, args)

    if is_strict_egress_enabled():
        raise PermissionError(
            "[ERR_HGNULL_EGRESS_BLOCKED] Strict egress cannot cover an external Claude Code process."
        )

    binary = resolve_external_process_command(external_process_command(claude_code))
    if not binary:
        raise SystemExit(_MISSING)

    layout = resolve_provider_home("claude")
    env = build_isolated_harness_env(
        "claude",
        extra_env={
            "CLAUDE_CONFIG_DIR": str(layout.root),
            **_CLAUDE_ENV_DEFAULTS,
        },
        preserve_macos_user=True,
    )
    if sys.platform == "darwin" and not ensure_isolated_macos_keychain(
        layout.home, force_unlock=True, create_home_dir=True
    ):
        raise SystemExit(
            "Could not initialize or unlock the isolated macOS keychain for Claude Code. "
            "Verify permissions under your hgnull home directory and try again."
        )
    try:
        proc = subprocess.run(
            [binary, "auth", subcmd],
            env=env,
            cwd=str(layout.home),
            check=False,
        )
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except OSError:
        raise SystemExit("Could not start the configured Claude Code executable.") from None
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)
    return True


def _classify_error(error: Exception, **_: Any) -> dict | None:
    from .client import ClaudeCodeRunError

    if isinstance(error, PermissionError) and "ERR_HGNULL_EGRESS_BLOCKED" in str(error):
        return {"reason": "unknown", "retryable": False, "should_fallback": False}
    if isinstance(error, ClaudeCodeRunError):
        # A failed print run can already have used quota. Avoid repeating it automatically.
        return {"reason": "unknown", "retryable": False, "should_fallback": True}
    return None


class ClaudeCodeProfile(ProviderProfile):
    def external_auth_evidence(self) -> tuple[bool, None]:
        return False, None  # Availability says nothing about the native account.

    def missing_credentials_hint(self) -> str:
        return _LOGIN

    def create_client(self, **client_kwargs: Any):
        from hermes_cli.auth_external_process import external_process_command, resolve_external_process_command
        from .client import ClaudeCodeClient

        command = resolve_external_process_command(external_process_command(self))
        if not command:
            raise RuntimeError(_MISSING)
        return ClaudeCodeClient(command=command, args=self.process_args, base_url=self.base_url,
                                timeout=client_kwargs.get("timeout"))


claude_code = ClaudeCodeProfile(
    name="claude-code", display_name="Claude Code (local CLI)",
    description="Use your local Claude Code client. " + _LOGIN,
    base_url="process://claude-code", auth_type="external_process", strict_client=True,
    process_command="claude", process_command_env_vars=("HGNULL_CLAUDE_CODE_PATH",), process_args=_ARGS,
    process_uses_pool=False, login_args=(), auth_handler=_auth, classify_api_error=_classify_error,
    account_card={"flow": "external",
                  "subtitle": "Sign-in stays in Claude Code. Select this client to send tasks and tool results to it."},
    account_status=_account_status, supports_health_check=False, supports_model_listing=False,
    supports_streaming=False, supports_vision_tool_messages=False,
    fallback_models=_MODELS, static_models=_MODELS, picker_after="anthropic", registry_after="anthropic",
)
register_provider(claude_code)
