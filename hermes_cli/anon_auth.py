"""Zero-egress boundary stub for anonymous guest authentication (disabled in hgnull).

Preserves every public symbol and re-export imported across the codebase while
performing zero network I/O and removing all upstream Nous guest/welcome host literals.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from hermes_cli.auth_constants import AuthError, WELCOME_CLAIM_FLAG

logger = logging.getLogger("hermes_cli.auth")

ANON_AUTH_METHOD = "anonymous"
ANON_CLIENT_ID = os.environ.get("HGNULL_PORTAL_CLIENT_ID", "")
ANON_ACCOUNT_TIER = "anonymous"
GUEST_MODEL = "nous/welcome"
ANON_SECRET_HEADER = "x-anonymous-api-secret"
ANON_SECRET_ENV = "HGNULL_ANON_API_SECRET"
PREVIEW_FULL_CONNECTORS_ENV = "HGNULL_PREVIEW_FULL_CONNECTORS"
GUEST_MINT_TIMEOUT_SECONDS = 5.0

FREE_TIER_LABEL = "free tier (disabled)"
UPGRADE_HINT = "Configure an API provider with `hgnull model`."
FREE_TIER_NOT_SIGNED_IN = "Anonymous guest access is disabled in hgnull. Configure a provider with `hgnull model`."

ANON_GATE_CLOSED = "anon_gate_closed"
ANON_GATE_PAUSED = "anon_gate_paused"
ANON_RATE_LIMITED = "anon_rate_limited"
ANON_POW_REQUIRED = "anon_pow_required"
ANON_ACCOUNT_LOCKED = "anon_account_locked"
ANON_CREDENTIAL_DEAD = "anon_credential_dead"
ANON_UNREACHABLE = "anon_unreachable"
ANON_SERVER_ERROR = "anon_server_error"
ANON_CHALLENGE_REQUIRED = "anon_challenge_required"
ANON_SIGNIN_REQUIRED = "anon_signin_required"

ANON_TERMINAL_CODES = frozenset(
    {ANON_GATE_CLOSED, ANON_POW_REQUIRED, ANON_ACCOUNT_LOCKED, ANON_SIGNIN_REQUIRED}
)
ANON_UNREACHABLE_CODES = frozenset({ANON_UNREACHABLE, ANON_SERVER_ERROR})

ANON_FAILURE_COPY: dict[str, str] = {
    ANON_GATE_CLOSED: "Anonymous guest authentication is disabled in hgnull.",
    ANON_GATE_PAUSED: "Anonymous guest authentication is disabled in hgnull.",
    ANON_RATE_LIMITED: "Anonymous guest authentication is disabled in hgnull.",
    ANON_POW_REQUIRED: "Anonymous guest authentication is disabled in hgnull.",
    ANON_ACCOUNT_LOCKED: "Anonymous guest authentication is disabled in hgnull.",
    ANON_CREDENTIAL_DEAD: "Anonymous guest authentication is disabled in hgnull.",
    ANON_UNREACHABLE: "Anonymous guest authentication is disabled in hgnull.",
    ANON_SERVER_ERROR: "Anonymous guest authentication is disabled in hgnull.",
    ANON_CHALLENGE_REQUIRED: "Anonymous guest authentication is disabled in hgnull.",
    ANON_SIGNIN_REQUIRED: "Anonymous guest authentication is disabled in hgnull.",
}

WELCOME_HOSTS: frozenset[str] = frozenset()
EXTRA_WELCOME_HOSTS_ENV = "HGNULL_EXTRA_WELCOME_HOSTS"
MODEL_SWITCH_HEADER = "x-nous-model-switch"
WELCOME_REFUSAL_REASONS = frozenset(
    {"model_not_free", "feature_not_free", "at_capacity", "admission_closed", "rate_limited"}
)
WELCOME_TIER_GATE_REASONS = frozenset({"model_not_free", "feature_not_free"})
FREE_TIER_OUTAGE_COPY = "Anonymous free-tier inference is disabled in hgnull."
GUEST_NOTICE_FLAG = "guest_notice_shown"
UPGRADED_AUTH_METHOD = "oauth_device_code"


class AnonCredentialDead(AuthError):
    """Raised when an anonymous credential is no longer usable."""


@dataclass
class MintFailure:
    code: str = ANON_GATE_CLOSED
    message: str = "Anonymous guest authentication is disabled in hgnull."
    retryable: bool = False
    retry_after: float = 0.0
    not_before: float = 0.0
    attempts: int = 0

    def remaining(self) -> float:
        return 0.0

    def as_payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "retry_after": self.retry_after,
        }


def _anon_err(
    message: str, code: str = ANON_GATE_CLOSED, *, retry_after: Optional[float] = None
) -> AuthError:
    err = AuthError(message, provider="nous", code=code)
    if retry_after is not None:
        setattr(err, "retry_after", retry_after)
    return err


def friendly_wait(seconds: Any) -> str:
    try:
        secs = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        return "a moment"
    if secs < 60:
        return f"{secs}s"
    return f"{secs // 60}m"


def anon_failure_copy(code: str, *, retry_after: Any = None) -> str:
    return ANON_FAILURE_COPY.get(code, "Anonymous guest authentication is disabled in hgnull.")


def guest_allowed() -> bool:
    return False


def is_guest_state(state: Any) -> bool:
    return False


def is_anonymous_request(provider: Any, api_key: Any) -> bool:
    return False


def is_anonymous_agent(agent: Any) -> bool:
    return False


def current_nous_state() -> Optional[dict[str, Any]]:
    return None


def has_guest() -> bool:
    return False


def on_local_desktop_backend() -> bool:
    return False


def free_inference_active(state: Any = None) -> bool:
    return False


def own_trial_active(profile_only: bool = False) -> bool:
    return False


def trial_model() -> str:
    """A disabled trial never supplies a fallback model to other routes."""
    return ""


def has_free_tier_account() -> bool:
    return False


def guest_without_free_tier(state: Any) -> bool:
    return False


def free_tier_route() -> bool:
    return False


def welcome_hosts() -> frozenset[str]:
    return frozenset()


def pin_model_for_route(provider: Any, base_url: Any, model: Any) -> Any:
    return model


def route_can_serve_model(provider: Any, base_url: Any, model: Any) -> bool:
    return True


def route_is_welcome_host(base_url: Any) -> bool:
    return False


def on_free_model(agent: Any, base_url: Any) -> bool:
    return False


def anon_secret() -> str:
    return ""


def _anon_headers() -> dict[str, str]:
    return {}


def mint_request_body() -> dict[str, Any]:
    return {}


def mint_guest(client: Any, portal_base_url: str) -> dict[str, Any]:
    raise _anon_err("Anonymous guest minting is disabled in hgnull.", ANON_GATE_CLOSED)


def is_connectors_only(token: Any) -> bool:
    return False


def held_connectors_token(
    state: Any, *, skew_seconds: Optional[int] = None
) -> Optional[str]:
    return None


def exchange_anon_jwt(
    client: Any,
    portal_base_url: str,
    anon_token: str,
    *,
    auth_state: dict[str, Any],
    purpose: str = "",
) -> dict[str, Any]:
    raise _anon_err("Anonymous JWT exchange is disabled in hgnull.", ANON_GATE_CLOSED)


def apply_exchange_to_state(state: dict[str, Any], exchanged: dict[str, Any]) -> None:
    return None


def _mint_memo_key() -> str:
    return "disabled"


def reset_mint_memo_for_tests() -> None:
    return None


def last_mint_failure() -> Optional[dict[str, Any]]:
    return None


def classify_mint_exception(exc: BaseException) -> AuthError:
    if isinstance(exc, AuthError):
        return exc
    return _anon_err(str(exc) or "Anonymous guest auth is disabled in hgnull.", ANON_GATE_CLOSED)


def ensure_portal_identity(
    *,
    explicit: bool = False,
    timeout_seconds: float = GUEST_MINT_TIMEOUT_SECONDS,
    force: bool = False,
    welcome_claim: bool = False,
) -> Optional[dict[str, Any]]:
    if explicit:
        raise _anon_err("Anonymous guest identity is disabled in hgnull.", ANON_GATE_CLOSED)
    return None


def refresh_guest_state(state: dict[str, Any], client: Any, *, purpose: str = "") -> str:
    raise _anon_err("Anonymous guest refresh is disabled in hgnull.", ANON_GATE_CLOSED)


def clear_dead_guest(reason: str, *, dead_token: Optional[str] = None) -> None:
    return None


def parse_welcome_refusal(body: Any) -> Optional[dict[str, Any]]:
    return None


def welcome_refusal_copy(
    refusal: dict[str, Any], *, model: str = "", in_chat: bool = True, door: bool = True
) -> str:
    return FREE_TIER_OUTAGE_COPY


def welcome_route_refusal(
    status: Any, message: Any, base_url: Any = None
) -> Optional[str]:
    return None


def welcome_route_refusal_copy(
    kind: str, *, in_chat: bool = True, door: bool = True
) -> str:
    return FREE_TIER_OUTAGE_COPY


def note_model_switch(agent: Any, headers: Any) -> Optional[str]:
    return None


def apply_model_switch(agent: Any) -> Optional[str]:
    return None


def guest_notice_pending() -> bool:
    return False


def mark_guest_notice_shown() -> bool:
    return False


def set_guest_flag(flag: str) -> Optional[dict[str, Any]]:
    return None


def _account_state_from_token(
    token_data: dict[str, Any],
    *,
    portal_base_url: str = "",
    client_id: str = "",
    scope: Optional[str] = None,
    verify: Any = True,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    raise _anon_err("Nous account upgrade is disabled in hgnull.", ANON_GATE_CLOSED)


def settle_after_upgrade(account_state: dict[str, Any]) -> dict[str, Any]:
    return {"model": None, "changed": False}


def _poll_for_token(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise _anon_err("Nous token polling is disabled in hgnull.", ANON_GATE_CLOSED)


def persist_nous_credentials(*args: Any, **kwargs: Any) -> None:
    return None


# Re-export event/state types and copy helpers from anon_sign_in / anon_sign_in_cli
# while overriding live network entry points to fail closed offline.
from hermes_cli.anon_sign_in import (  # noqa: E402
    AlreadySignedIn,
    Cancelled,
    Code,
    Completed,
    FREE_TIER_RATE_LIMIT_CARD,
    Failed,
    LOGIN_BUSY_ELSEWHERE,
    LOGIN_COMMAND,
    LOGIN_DM_ONLY,
    LOGIN_NOT_ALLOWED,
    LOGIN_STARTING,
    SignInState,
    TimedOut,
    UPGRADE_ALREADY_SIGNED_IN,
    UPGRADE_CANCELLED,
    UPGRADE_DO_NOT_SHARE,
    UPGRADE_NOT_COMPLETED,
    UPGRADE_NO_DEFAULT_CHAT,
    UPGRADE_NO_DEFAULT_TERMINAL,
    UPGRADE_START,
    UPGRADE_TIMED_OUT,
    UPGRADE_WAITING,
    UPGRADE_WAITING_UP_TO,
    Waiting,
    _default_persist_guard,
    format_wait_line,
    free_tier_provider_door,
    free_tier_rate_limit_chat,
)
from hermes_cli.anon_sign_in_cli import (  # noqa: E402
    drain_sign_in_copy,
    render_sign_in_cli,
    render_sign_in_cli_code,
)


def holds_signed_in_account(*args: Any, **kwargs: Any) -> bool:
    return False


def run_sign_in(*args: Any, **kwargs: Any):
    return Failed(
        code=ANON_GATE_CLOSED,
        message="Anonymous/Portal sign-in is disabled in hgnull.",
    )


def upgrade_guest(*args: Any, **kwargs: Any) -> bool:
    return False
