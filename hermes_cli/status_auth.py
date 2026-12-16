"""Credential sections of `hgnull status`, run through ``status._SECTIONS`` with its shared context.
Origin helpers (``_row``, ``_first_env_value``, ...) are resolved through the ``hermes_cli.status``
module object so tests that monkeypatch that module keep working."""

from datetime import datetime, timezone, UTC

from hermes_cli.auth import AuthError
from hermes_cli.nous_account import (
    format_nous_portal_entitlement_message, get_nous_portal_account_info)
from hermes_cli.nous_subscription import get_nous_subscription_features
from tools.tool_backend_helpers import managed_nous_tools_enabled
from hermes_cli.credential_presence import pool_holds_credential_for
from hermes_time import safe_strftime


def _format_iso_timestamp(value) -> str:
    """Format ISO timestamps for status output, converting to local timezone."""
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return "(unknown)"
    try:
        parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except Exception:
        return "(unknown)"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return safe_strftime(parsed.astimezone(), "%Y-%m-%d %H:%M:%S %Z")


def _qwen_expiry(expires_at_ms) -> str:
    try:
        return datetime.fromtimestamp(int(expires_at_ms) / 1000, tz=UTC).isoformat()
    except (OSError, OverflowError, TypeError, ValueError):
        return "(unknown)"


def _oauth_block(name: str, status: dict, hint: str, rows) -> None:
    """Print an OAuth provider row plus its conditional detail lines.

    ``rows`` are ``(label, status_key, formatter, gate)``: a detail prints when the raw value is
    truthy and ``gate`` is None or equals the logged-in state (False = only while logged out).
    """
    logged_in = bool(status.get("logged_in"))
    _status._row(name, logged_in, "logged in" if logged_in else f"not logged in (run: {hint})")
    for label, key, fmt, gate in rows:
        raw = status.get(key)
        if raw and (gate is None or gate == logged_in):
            _status._detail(label, fmt(raw))


# Values may be a single env var name (str) or a tuple of alternates (first found wins).
_API_KEYS: dict[str, str | tuple[str, ...]] = {
    "OpenRouter": "OPENROUTER_API_KEY", "OpenAI": "OPENAI_API_KEY",
    "Google / Gemini": ("GOOGLE_API_KEY", "GEMINI_API_KEY"), "DeepSeek": "DEEPSEEK_API_KEY",
    "xAI / Grok": "XAI_API_KEY", "NVIDIA NIM": "NVIDIA_API_KEY", "Z.AI / GLM": "GLM_API_KEY",
    "Kimi": "KIMI_API_KEY", "StepFun Step Plan": "STEPFUN_API_KEY", "MiniMax": "MINIMAX_API_KEY",
    "MiniMax-CN": "MINIMAX_CN_API_KEY", "DeepInfra": "DEEPINFRA_API_KEY", "Firecrawl": "FIRECRAWL_API_KEY",
    "Tavily": "TAVILY_API_KEY", "Perplexity": "PERPLEXITY_API_KEY",
    "Browser Use": "BROWSER_USE_API_KEY",  # Optional — local browser works without this
    "Browserbase": "BROWSERBASE_API_KEY",  # Optional — direct credentials only
    "FAL": "FAL_KEY", "ElevenLabs": "ELEVENLABS_API_KEY", "GitHub": "GITHUB_TOKEN"}

def _render_oauth_blocks(statuses):
    # Only output UI labels, login state and validated metadata. Provider errors can contain tokens.
    file_row = ("Auth file:", "auth_store", lambda _: "configured", None)
    refresh_row = ("Refreshed:", "last_refresh", _format_iso_timestamp, None)
    error_row = ("Error:", "error", lambda _: "Authentication failed. Sign in again.", False)
    _oauth_block("OpenAI Codex", statuses.get("codex", {}), "hgnull model", (file_row, refresh_row, error_row))
    _oauth_block("Qwen OAuth", statuses.get("qwen", {}), "hgnull model", (
        ("Auth file:", "auth_file", lambda _: "configured", None),
        ("Access exp:", "expires_at_ms", _qwen_expiry, None),
        ("Status:", "error", lambda _: "Qwen OAuth is disabled. Configure an API-key provider with hgnull model.", False)))
    _oauth_block("MiniMax OAuth", statuses.get("minimax", {}), "hgnull auth add minimax-oauth", (
        ("Region:", "region", lambda r: "cn" if r == "cn" else "global", True),
        ("Access exp:", "expires_at", _format_iso_timestamp, None), error_row))
    _oauth_block("xAI OAuth", statuses.get("xai", {}), "hgnull auth add xai-oauth", (file_row, refresh_row, error_row))


# Nous Tool Gateway per-feature state: first matching (predicate(feature, nous_auth), text(feature)).
_FEATURE_STATES = (
    (lambda f, _: f.managed_by_nous, lambda f: "active via Nous subscription"),
    (lambda f, _: f.active, lambda f: f"active via {f.current_provider or 'configured provider'}"),
    (lambda f, auth: f.included_by_default and auth, lambda f: "included by subscription, not currently selected"),
    (lambda f, auth: f.key == "modal" and auth, lambda f: "available via subscription (optional)"))


def _render_api_keys(ctx):
    _status._section("API Keys")
    from hermes_cli.auth import get_anthropic_key
    # Anthropic uses the dedicated lookup (it also resolves OAuth tokens).
    for name, env_ref in (*_API_KEYS.items(), ("Anthropic", get_anthropic_key)):
        value = env_ref() if callable(env_ref) else _status._first_env_value(env_ref)
        pool_env = "ANTHROPIC_API_KEY" if callable(env_ref) else env_ref
        if not value and pool_holds_credential_for(pool_env):
            _status._row(name, True, "(auth pool)")
            continue
        _status._row(name, bool(value), "configured" if value else "not configured")


def _render_auth_providers(ctx):
    _status._section("Auth Providers")
    from hermes_cli import auth
    try:
        # Read-only display: the refresh-free snapshot, so `hermes status` never performs an OAuth
        # refresh or burns a single-use refresh token.
        nous_status = auth.get_nous_auth_status_local()
        statuses = {"codex": auth.get_codex_auth_status() or {}, "qwen": auth.get_qwen_auth_status() or {},
                    "minimax": auth.get_minimax_oauth_auth_status() or {}}
    except Exception:
        nous_status, statuses = {}, {}
    # xAI OAuth is guarded separately so an import failure there cannot disrupt the other rows.
    try:
        statuses["xai"] = auth.get_xai_oauth_auth_status() or {}
    except Exception:
        statuses["xai"] = {}

    info = None
    if any(nous_status.get(k) for k in ("logged_in", "access_token", "portal_base_url",
                                        "inference_credential_present", "error_code")):
        try:
            info = get_nous_portal_account_info()
        except Exception:
            pass
    ctx.nous_account_info = info
    ctx.nous_logged_in = logged_in = bool(nous_status.get("logged_in") or (info and info.logged_in))
    ctx.nous_inference_present = inference = bool(
        nous_status.get("inference_credential_present") or (info and info.inference_credential_present)
    )
    if nous_status.get("free_tier"):
        # Free tier: never rendered as an account login (no account ids, no refresh row).
        from hermes_cli.anon_auth import FREE_TIER_LABEL, GUEST_MODEL, UPGRADE_HINT
        _status._row("Custom Portal", True, f"{FREE_TIER_LABEL} · {GUEST_MODEL}")
        _status._detail("", UPGRADE_HINT)
        inference_url = nous_status.get("inference_base_url")
        if inference_url:
            _status._detail("Inference:", "configured")
        _render_oauth_blocks(statuses)
        return
    nous_error = nous_status.get("error")
    _status._row("Custom Portal", logged_in,
         "logged in" if logged_in else "not logged in (Nous inference key configured)" if inference
         else "not logged in (run: hgnull portal)")
    portal_url = nous_status.get("portal_base_url") or "(unknown)"
    inference_url = nous_status.get("inference_base_url") or (info.inference_base_url if info else None)
    for label, value, show in (
        ("Portal URL:", "configured" if portal_url != "(unknown)" else "(unknown)", logged_in or portal_url != "(unknown)" or nous_error),
        ("Inference:", "configured", inference and inference_url),
        ("Access exp:", _format_iso_timestamp(nous_status.get("access_expires_at")),
         logged_in or nous_status.get("access_expires_at")),
        ("Key exp:", _format_iso_timestamp(nous_status.get("agent_key_expires_at")),
         logged_in or inference or nous_status.get("agent_key_expires_at")),
        ("Refresh:", "yes" if nous_status.get("has_refresh_token") else "no",
         logged_in or nous_status.get("has_refresh_token")),
        ("Error:", "Authentication failed. Sign in again.", nous_error)):
        if show:
            _status._detail(label, value)
    _render_oauth_blocks(statuses)


def _render_nous_gateway(ctx):
    if managed_nous_tools_enabled():
        features = get_nous_subscription_features(ctx.config)
        _status._section("Nous Tool Gateway")
        print("  Custom Portal   ✓ managed tools available" if features.nous_auth_present
              else "  Custom Portal   ✗ not logged in")
        for f in features.items():
            state = next((text(f) for match, text in _FEATURE_STATES if match(f, features.nous_auth_present)),
                         "not configured")
            _status._row(f.label, f.available or f.active or f.managed_by_nous, state, 15, " ")
    elif ctx.nous_logged_in or ctx.nous_inference_present:
        # Nous OAuth without entitlement, or an opaque inference key without Portal account
        # information, cannot enable the Tool Gateway.
        _status._section("Nous Tool Gateway")
        message = format_nous_portal_entitlement_message(
            ctx.nous_account_info, capability="managed web, image, TTS, STT, browser, and Modal tools"
        )
        for line in (message or "").splitlines():
            print(f"  {line}")


def _render_apikey_providers(ctx):
    _status._section("API-Key Providers")

    def row(label, *env_vars):
        configured = bool(_status._first_env_value(env_vars)) or pool_holds_credential_for(env_vars)
        _status._row(label, configured, "configured" if configured else "not configured (run: hgnull model)", 16, " ")

    row("Z.AI / GLM", "GLM_API_KEY", "ZAI_API_KEY", "Z_AI_API_KEY")
    row("Kimi / Moonshot", "KIMI_API_KEY")
    row("StepFun Step Plan", "STEPFUN_API_KEY")
    row("MiniMax", "MINIMAX_API_KEY")
    row("MiniMax (China)", "MINIMAX_CN_API_KEY")
    row("DeepInfra", "DEEPINFRA_API_KEY")

    # LM Studio reachability: probe only when it is the active provider so users with foreign
    # configs see no noise. Auth rejection vs. a silent empty list is the common support case.
    # Not for a profile a plugin runs elsewhere: the address is in config.yaml, which that backend
    # writes, and its model is reached from there, not from this host.
    from hermes_cli.profiles_run_elsewhere import home_runs_elsewhere
    if _status._effective_provider_label() == "LM Studio" and not home_runs_elsewhere(_status.get_hermes_home()):
        from hermes_cli.models_local import probe_lmstudio_models
        model_cfg = ctx.config.get("model")
        base = ((model_cfg.get("base_url") if isinstance(model_cfg, dict) else None)
                or _status.get_env_value("LM_BASE_URL") or "http://127.0.0.1:1234/v1")
        try:
            models = probe_lmstudio_models(api_key=_status.get_env_value("LM_API_KEY") or "",
                                           base_url=base, timeout=1.5)
            ok = models is not None
            msg = f"reachable ({len(models)} model(s))" if ok else "unreachable"
        except AuthError:
            ok, msg = False, "auth rejected — set LM_API_KEY"
        _status._row("LM Studio", ok, msg, 16, " ")


import hermes_cli.status as _status
