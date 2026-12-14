"""Local Claude Code client. Discovery never starts the CLI or probes its account."""

from __future__ import annotations

from typing import Any

from providers import register_provider
from providers.base import ProviderProfile

_MODELS = ("sonnet", "opus", "haiku", "fable")
_MISSING = "Install Claude Code on PATH or set HGNULL_CLAUDE_CODE_PATH to its executable."
_LOGIN = (
    'Sign in with `CLAUDE_CONFIG_DIR="${HGNULL_HOME:-$HOME/.hgnull}/providers/claude" claude auth login`, '
    "then select Claude Code in `hgnull model`."
)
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


def _auth(action: str, args: Any) -> bool:
    from agent.isolation import resolve_provider_home
    from agent.turn_failure_copy import render_login_command
    from hermes_cli.auth_external_process import external_process_command

    command = external_process_command(claude_code)
    if not _account_status()["configured"]:
        print(_MISSING)
        return True
    verb = {"status": "status", "logout": "logout", "disconnect": "logout"}.get(action, "login")
    claude_dir = str(resolve_provider_home("claude", create=False).root)
    login = render_login_command([command, "auth", verb]) or f"claude auth {verb}"
    print(f'Manage sign-in directly in Claude Code. Run `CLAUDE_CONFIG_DIR="{claude_dir}" {login}`.')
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
    process_uses_pool=False, login_args=("auth", "login"), auth_handler=_auth, classify_api_error=_classify_error,
    account_card={"flow": "external",
                  "subtitle": "Sign-in stays in Claude Code. Select this client to send tasks and tool results to it."},
    account_status=_account_status, supports_health_check=False, supports_model_listing=False,
    supports_streaming=False, supports_vision_tool_messages=False,
    fallback_models=_MODELS, static_models=_MODELS, picker_after="anthropic", registry_after="anthropic",
)
register_provider(claude_code)
