"""Anthropic API credentials and compatibility handling for legacy profile grants.

Claude Code runs separately under the native provider. This module never opens
its files, accesses Keychain items or mints consumer subscription credentials.
"""

import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional

from hermes_constants import get_hermes_home
from utils import atomic_json_write, base_url_host_matches, base_url_hostname
from agent.secret_scope import get_secret as _get_secret

logger = logging.getLogger(__name__)

def _getenv(name: str, default: str = "") -> str:
    """Profile-scoped os.getenv for credential reads (fail-closed on unscoped reads when multiplexing)."""
    val = _get_secret(name, default)
    return val if val is not None else default


def _first_env(*names: str) -> str:
    """First non-blank (stripped) value among *names*, else ''."""
    return next((v for v in (_getenv(n).strip() for n in names) if v), "")


def _is_oauth_token(key: str) -> bool:
    """True for Anthropic OAuth/setup tokens (sk-ant-oat*, eyJ JWTs, cc-); False for the Console
    API-key families sk-ant-api*, sk-ant-usr*, sk-ant-svc* and sk-ant-admin* (#133856) — they pay
    per token and authenticate as x-api-key, so the Claude Code identity must not ride along.
    Unknown sk-ant-* prefixes still classify as OAuth so OAuth prefixes Anthropic ships later keep working."""
    if not key or key.startswith(("sk-ant-api", "sk-ant-usr", "sk-ant-svc", "sk-ant-admin")):
        return False
    return key.startswith(("sk-ant-", "eyJ", "cc-"))


def is_native_anthropic_host(base_url: Any) -> bool:
    """True when *base_url* is exactly ``api.anthropic.com`` (an empty base_url is the native default)."""
    text = str(base_url or "").strip()
    return not text or base_url_hostname(text) == "api.anthropic.com"


def anthropic_route_is_oauth(base_url: Any, credential: Any, *, provider: Optional[str] = None) -> bool:
    """Determine whether an Anthropic Messages route uses OAuth.

    The route qualifies when it is the ``anthropic`` provider itself or its host is exactly
    ``api.anthropic.com`` (an empty base_url is the native default) — a named custom provider
    pointed at the native host carries the same protocol, while third-party Anthropic-protocol
    endpoints never do. ``credential``
    is a static string or a ``key_cmd``/per-request callable token source; a callable is
    materialized once for the shape test (``CommandTokenSource`` caches, so this never double-mints)
    and a mint failure classifies as non-OAuth — the wire client surfaces the real error.
    """
    if not (is_native_anthropic_host(base_url) or (provider or "").strip().lower() == "anthropic"):
        return False
    if callable(credential) and not isinstance(credential, str):
        try:
            credential = credential()
        except Exception:
            return False
    return isinstance(credential, str) and _is_oauth_token(credential)


class CredentialPersistError(RuntimeError):
    """A rotated single-use credential could not be durably committed. The refresh POST already spent the old
    refresh token, so a swallowed write failure leaves a consumed pair on disk that later replays as invalid_grant."""

    def __init__(self, path: Any, cause: BaseException) -> None:
        super().__init__(f"failed to durably persist rotated Anthropic credentials to {path}: {cause}")
        self.path = path


def _load_json_if_exists(path: Path, what: str) -> Optional[Any]:
    """Parsed JSON from *path*, or None when missing/unreadable/corrupt (debug-logged)."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError) as e:
        logger.debug("Failed to read %s: %s", what, e)
        return None


def _atomic_write_private_json(path: Path, payload: Any) -> None:
    """0600-from-creation temp file + fsync + atomic replace (the token is never briefly umask-readable).
    The shared root and profile directories retain their configured permissions."""
    atomic_json_write(path, payload, mode=0o600)


def _commit_private_json(path: Path, payload: Any, what: str) -> None:
    """Atomic private write; any failure becomes ``CredentialPersistError`` (the commit step of a rotation)."""
    try:
        _atomic_write_private_json(path, payload)
    except (OSError, ValueError) as e:
        logger.error("Failed to write refreshed %s: %s", what, type(e).__name__)
        raise CredentialPersistError(path, e) from e


# ── Spent-rotation registry: fingerprints of secrets whose refresh POST succeeded but whose replacement never
# reached its store. Two scopes: process-local (OrderedDict) and a durable sidecar next to the shared singleton
# file so OTHER processes fail closed too. Non-reversible digests; never cleared.
_SPENT_ROTATION_LOCK = threading.Lock()
# Fingerprints of Claude Code refresh tokens the endpoint rejected terminally: the WARNING fires once per token
# per process and later attempts skip the POST (a re-login rotates the token, so a new one is tried normally).
_DEAD_REFRESH_TOKEN_FINGERPRINTS: set = set()
_SPENT_ROTATION_FINGERPRINTS: OrderedDict[str, None] = OrderedDict()
_SPENT_ROTATION_MAX_TRACKED = 64
_SPENT_ROTATION_SIDECAR_COMMENT = (
    "Non-secret one-way fingerprints of Anthropic OAuth credentials whose rotation was "
    "consumed server-side but never durably committed. Written by hgnull so sibling "
    "processes sharing this credential source fail closed instead of replaying a spent "
    "single-use refresh token."
)


def _spent_rotation_sidecar_path(source_path: Path) -> Path:
    return source_path.with_name(source_path.name + ".hgnull-spent-rotations.json")


def spent_rotation_source_path(source: Any) -> Optional[Path]:
    """Map a pool-entry source to the shared singleton file it borrows from (or None)."""
    getter = _SINGLETON_SOURCE_PATHS.get(source) if isinstance(source, str) else None
    return getter() if getter else None


def _read_spent_rotation_sidecar(source_path: Optional[Path]) -> set:
    if source_path is None:
        return set()
    try:
        raw = json.loads(
            _spent_rotation_sidecar_path(source_path).read_text(encoding="utf-8-sig")
        )
    except (OSError, ValueError):
        return set()
    fingerprints = raw.get("fingerprints") if isinstance(raw, dict) else None
    return {fp for fp in fingerprints if isinstance(fp, str) and fp} if isinstance(fingerprints, list) else set()


def _append_spent_rotation_sidecar(source_path: Path, fingerprints: list) -> None:
    """Merge fingerprints into the sidecar (atomic replace; caller holds the path lock). Fail-soft: a sidecar
    write failure must never mask the process-local verdict."""
    sidecar = _spent_rotation_sidecar_path(source_path)
    try:
        merged = _read_spent_rotation_sidecar(source_path)
        from agent.credential_persistence import is_legacy_secret_fingerprint
        if any(is_legacy_secret_fingerprint(fp) for fp in merged):
            # Preserve the source quarantine even when the rolling list fills.
            return
        merged.update(fingerprints)
        payload = json.dumps({
            "version": 1,
            "comment": _SPENT_ROTATION_SIDECAR_COMMENT,
            "fingerprints": sorted(merged)[-_SPENT_ROTATION_MAX_TRACKED * 4 :],
        }, indent=2)
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        tmp = sidecar.with_name(sidecar.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, sidecar)
    except Exception:
        logger.debug("Failed to persist spent-rotation fingerprints")


def _fingerprint(secret: Any) -> Optional[str]:
    from agent.credential_persistence import fingerprint_secret_value
    value = str(secret or "").strip()
    return fingerprint_secret_value(value) if value else None


def mark_rotation_consumed_uncommitted(*secrets: Any, source_path: Optional[Path] = None) -> None:
    """Record the pre-rotation pair of a refresh whose replacement never committed; with ``source_path`` the
    verdict is also persisted to that singleton's sidecar."""
    recorded = [fp for fp in map(_fingerprint, secrets) if fp]
    with _SPENT_ROTATION_LOCK:
        for fingerprint in recorded:
            _SPENT_ROTATION_FINGERPRINTS.pop(fingerprint, None)
            _SPENT_ROTATION_FINGERPRINTS[fingerprint] = None
            while len(_SPENT_ROTATION_FINGERPRINTS) > _SPENT_ROTATION_MAX_TRACKED:
                _SPENT_ROTATION_FINGERPRINTS.popitem(last=False)
    if recorded and source_path is not None:
        _append_spent_rotation_sidecar(source_path, recorded)


def is_rotation_consumed_uncommitted(secret: Any, *, source_path: Optional[Path] = None) -> bool:
    """True when *secret* belongs to a rotation that was spent but not committed."""
    fingerprint = _fingerprint(secret)
    if not fingerprint:
        return False
    with _SPENT_ROTATION_LOCK:
        if fingerprint in _SPENT_ROTATION_FINGERPRINTS:
            return True
    recorded = _read_spent_rotation_sidecar(source_path)
    if fingerprint in recorded:
        return True
    # An old spent record cannot prove which token is safe. Quarantine just
    # this singleton. A fresh, independently authorized grant stays eligible.
    from agent.credential_persistence import is_legacy_secret_fingerprint
    return any(is_legacy_secret_fingerprint(fp) for fp in recorded)


def entry_rotation_is_spent(entry: Any) -> bool:
    """True when *entry*'s access or refresh token belongs to a rotation that was spent but not committed."""
    source_path = spent_rotation_source_path(getattr(entry, "source", None))
    return any(is_rotation_consumed_uncommitted(secret, source_path=source_path)
               for secret in (getattr(entry, "refresh_token", None), getattr(entry, "access_token", None)))


_SINGLETON_SOURCE_PATHS = {"hermes_pkce": lambda: _get_hermes_oauth_file()}


def read_claude_code_credentials() -> None:
    """Compatibility for integrations that ask about an external CLI login."""
    return None


def is_claude_code_token_valid(creds: dict[str, Any]) -> bool:
    """Non-expired access token (60s buffer); no expiresAt means managed key → valid if present; corrupt = expired."""
    expires_at = _stored_expires_at_ms(creds.get("expiresAt"))
    return int(time.time() * 1000) < (expires_at - 60_000) if expires_at else bool(creds.get("accessToken"))


# ── OAuth token endpoint ──


# OAuth ``error`` codes (RFC 6749 §5.2 + the provider's reuse detection) after which replaying the
# same refresh token can never succeed; only a fresh login recovers.
_OAUTH_GRANT_DEAD_CODES = frozenset({"invalid_grant", "invalid_token", "refresh_token_reused"})


class AnthropicOAuthError(ValueError):
    """Token endpoint rejected the request. ``code`` is the OAuth ``error`` field of the response body."""

    def __init__(self, status: int, code: str, description: str, *, what: str) -> None:
        self.status = status
        self.code = code
        detail = f" ({description})" if description else ""
        super().__init__(f"Anthropic token {what} failed: HTTP {status} {code or 'error'}{detail}")

    @property
    def relogin_required(self) -> bool:
        return self.status in (400, 401) and self.code in _OAUTH_GRANT_DEAD_CODES


def is_terminal_anthropic_refresh_error(exc: BaseException) -> bool:
    """True when retrying the same Anthropic refresh token cannot succeed (dead grant)."""
    return isinstance(exc, AnthropicOAuthError) and exc.relogin_required


def _finite_number(value: Any) -> Optional[float]:
    """*value* as a finite float, None for non-numbers (bools and numeric strings included), NaN and ±inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # an int past float range
        return None
    return number if math.isfinite(number) else None


def _stored_expires_at_ms(value: Any) -> int:
    """A stored ``expiresAt`` as int ms: 0 when absent (a managed key), -1 when corrupt so it reads as expired (#118714)."""
    if value is None or (not isinstance(value, bool) and value == 0):
        return 0
    number = _finite_number(value)
    return max(int(number), 1) if number is not None and number > 0 else -1


def refresh_anthropic_oauth_pure(refresh_token: str, *, use_json: bool = False) -> dict[str, Any]:
    """Legacy profile grants cannot be renewed by a third-party application."""
    raise AnthropicOAuthError(400, "invalid_grant", "Use the Claude Code provider or an Anthropic API key", what="refresh")


def is_external_subscription(entry: Any) -> bool:
    """Filter historical references even when a cached profile still holds one."""
    return getattr(entry, "source", "") in {
        "claude_code", "hermes_pkce", "manual:hermes_pkce", "env:CLAUDE_CODE_OAUTH_TOKEN",
    } or str(getattr(entry, "access_token", "") or "").startswith(("sk-ant-oat", "cc-"))


def _resolve_anthropic_pool_token() -> Optional[str]:
    """First available Anthropic OAuth token from credential_pool, read-only: enumerates with ``clear_expired=False,
    refresh=False`` (never ``select()``) so diagnostic call sites (account_usage, ``hgnull models``) never mutate
    auth.json or hit the network; refresh-on-expiry belongs to the API call path's pool recovery."""
    try:
        from agent.credential_pool import AUTH_TYPE_OAUTH, load_pool
        entries, _pending = load_pool("anthropic")._available_entries(clear_expired=False, refresh=False)
    except Exception:
        logger.debug("Failed to read Anthropic credential_pool", exc_info=True)
        return None
    for entry in entries:
        if is_external_subscription(entry):
            continue
        # access_token may be an explicit null on a persisted entry; None.strip() would crash the resolver.
        token = (getattr(entry, "access_token", None) or "").strip()
        if getattr(entry, "auth_type", None) != AUTH_TYPE_OAUTH or not token:
            continue
        # load_pool() re-seeds rows from the singleton files, so a spent-but-uncommitted rotation
        # (possibly from another process) looks healthy here.
        if entry_rotation_is_spent(entry):
            logger.debug("Skipping Anthropic pool entry %s: rotated-but-uncommitted credential", getattr(entry, "id", "?"))
            continue
        return token
    return None


def refresh_anthropic_token_for_failed_key(failed_api_key: str) -> Optional[str]:
    """Force-refresh the credential that issued *failed_api_key* after a 401; the new access token or ``None``.

    Shared by the main agent's 401 recovery and the auxiliary client. ``resolve_anthropic_token`` reads the pool
    without refreshing, so an agent with no bound pool would otherwise get its expired token back (#149065). A pool
    entry refreshes through the pool under the cross-process lock."""
    token = (failed_api_key or "").strip()
    if not token:
        return None
    from agent.credential_pool import load_pool
    pool = load_pool("anthropic")
    if pool.entry_id_for_api_key(token):
        refreshed = pool.try_refresh_matching(api_key_hint=token)
        return ((refreshed.access_token or "").strip() or None) if refreshed else None
    return None


def _available_anthropic_token(token: Optional[str], model: Optional[str]) -> Optional[str]:
    """Return *token* unless the pool holds an active cooldown for it on *model*.

    Only model-aware callers (the API-call paths) are gated: diagnostics that
    resolve a token without a model (usage display, model discovery) keep it.
    """
    if not token or not model:
        return token or None
    try:
        from agent.credential_pool import load_pool
        if load_pool("anthropic").token_is_blocked(token, model=model):
            return None
    except Exception:
        # Credential discovery must remain available when the pool store is
        # unavailable or malformed.
        logger.debug("Failed to check Anthropic model cooldown", exc_info=True)
    return token


def resolve_anthropic_token(*, model: Optional[str] = None) -> Optional[str]:
    """Prefer explicit credentials, then available grants in the local pool."""
    token = _first_env("ANTHROPIC_TOKEN", "ANTHROPIC_API_KEY")
    if token.startswith(("sk-ant-oat", "cc-")):
        token = _first_env("ANTHROPIC_API_KEY")
        if token.startswith(("sk-ant-oat", "cc-")):
            token = ""
    return _available_anthropic_token(token or _resolve_anthropic_pool_token(), model)


def native_anthropic_fallback_token(base_url: Any, *, model: Optional[str] = None) -> str:
    """``resolve_anthropic_token()`` for a native-anthropic route that has no key of its own, except
    at an Azure Foundry host: it rejects Claude Code OAuth tokens and must get its Azure key (#154242)."""
    if base_url_host_matches(str(base_url or ""), "azure.com"):
        return ""
    return resolve_anthropic_token(model=model) or ""


def _get_hermes_oauth_file() -> Path:
    return get_hermes_home() / ".anthropic_oauth.json"


def _root_hermes_oauth_file() -> Optional[Path]:
    """Global-root ``.anthropic_oauth.json`` inside a named profile (None in classic mode); used to commit a
    rotation of a grant the profile borrowed via the pool's root fallback."""
    try:
        from hermes_constants import get_default_hermes_root
        root = get_default_hermes_root()
        return None if root.resolve(strict=False) == get_hermes_home().resolve(strict=False) else root / ".anthropic_oauth.json"
    except Exception:
        return None


def read_hermes_oauth_credentials() -> None:
    """Legacy subscription grants remain on disk solely for explicit removal."""
    return None


def _write_hermes_oauth_credentials(
    access_token: str, refresh_token: Optional[str], expires_at_ms: Optional[int], *, target: Optional[Path] = None
) -> None:
    """Commit refreshed hermes_pkce tokens to ~/.hgnull/.anthropic_oauth.json (``CredentialPersistError`` on failure).
    ``target`` lets a named profile commit a grant it BORROWED from the global root back to the ROOT singleton
    instead of forking a copy under its own HGNULL_HOME; without this write-through the next ``load_pool()``
    re-seeds the stale (consumed) pair from the file over the rotated pool entry."""
    _commit_private_json(
        target if target is not None else _get_hermes_oauth_file(),
        {"accessToken": access_token, "refreshToken": refresh_token, "expiresAt": expires_at_ms},
        "hgnull OAuth credentials",
    )
