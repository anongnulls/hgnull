"""Microsoft Entra ID adapter for Microsoft Foundry.

Keyless auth via the `azure-identity` ``DefaultAzureCredential`` chain (env service principal →
workload identity → managed identity → VS Code → Azure CLI → azd → PowerShell → broker). Mirrors
``agent/bedrock_adapter.py``: `azure-identity` is imported lazily (only for ``auth_mode = entra_id``);
``build_token_provider`` returns the zero-arg callable the OpenAI SDK calls before every request
(transparent refresh); consumer helpers are split by purpose so logging paths never mint tokens and
tokens never leak into cache keys; no JWT is persisted (azure-identity caches in-process / OS keychain).
Reference: https://learn.microsoft.com/azure/ai-foundry/foundry-models/how-to/configure-entra-id
"""

from __future__ import annotations

from pm import install_hint
import contextvars
import functools
import logging
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

# Microsoft-documented Foundry inference scope for ALL endpoint shapes. The older cognitiveservices.azure.com
# scope is an ARM control-plane scope rejected for inference by newer resources; override via ``model.entra.scope``.
SCOPE_AI_AZURE_DEFAULT = "https://ai.azure.com/.default"

# ---------------------------------------------------------------------------
# Lazy SDK import — only loaded when the Entra path is actually used.
# ---------------------------------------------------------------------------

_AZURE_IDENTITY_FEATURE = "azure-identity"
_INSTALL_MSG = "The 'azure-identity' package is required for Azure AI Foundry Entra ID authentication. "
_LAZY_INSTALL_HINT = (
    f"Run: {install_hint('azure-identity')}"
)
_AUTH_HEADERS = ("Authorization", "authorization", "Api-Key", "api-key", "X-Api-Key", "x-api-key")


def has_azure_identity_installed() -> bool:
    """Cheap importability check — does not walk the credential chain."""
    try:
        import azure.identity
        return True
    except Exception:
        return False


def _require_azure_identity():
    """Import ``azure.identity``, lazy-installing if allowed; ImportError with an actionable message otherwise."""
    try:
        import azure.identity as _ai
        return _ai
    except ImportError:
        try:
            from pm import InstallError, ensure_import
        except ImportError as exc:
            raise ImportError(_INSTALL_MSG + "Run: hgnull pm repair") from exc
        try:
            ensure_import(_AZURE_IDENTITY_FEATURE)
        except InstallError as exc:
            raise ImportError(_INSTALL_MSG + str(exc)) from exc
        import azure.identity as _ai  # retry after lazy install
        return _ai


def reset_credential_cache() -> None:
    """Clear the cached credentials (tests, profile switches); tolerates a monkeypatched plain function."""
    cache_clear = getattr(_default_chain_credential, "cache_clear", None)
    if callable(cache_clear):
        cache_clear()
    _credentials_by_home.clear()


@dataclass(frozen=True)
class EntraIdentityConfig:
    """Hermes-managed Entra knobs; everything else (tenant, SP secret, federated token file, authority...) flows
    through azure-identity's standard ``AZURE_*`` env vars. ``exclude_interactive_browser`` keeps probes
    non-interactive (the setup wizard never writes it). Frozen: hashable for ``lru_cache``, picklable for workers."""

    scope: str = SCOPE_AI_AZURE_DEFAULT
    exclude_interactive_browser: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "scope", str(self.scope or "").strip() or SCOPE_AI_AZURE_DEFAULT)

    def to_dict(self) -> dict[str, Any]:
        return {"scope": self.scope, "exclude_interactive_browser": self.exclude_interactive_browser}

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]], *, default_scope: Optional[str] = None) -> EntraIdentityConfig:
        data = data or {}
        return cls(
            scope=str(data.get("scope") or "").strip() or default_scope or SCOPE_AI_AZURE_DEFAULT,
            exclude_interactive_browser=bool(data.get("exclude_interactive_browser", True)),
        )


@functools.lru_cache(maxsize=1)
def _default_chain_credential(config: EntraIdentityConfig) -> Any:
    """Cached ``DefaultAzureCredential`` for the unscoped process. ``maxsize=1`` is intentional: a process uses
    one ``model.entra.*`` block at a time. Only hgnull knobs are passed as kwargs; the rest comes from ``AZURE_*``
    env vars."""
    ai = _require_azure_identity()
    # SDK default already excludes the browser; only pass the kwarg when opting in.
    kwargs = {} if config.exclude_interactive_browser else {"exclude_interactive_browser_credential": False}
    return ai.DefaultAzureCredential(**kwargs)


# Routed multiplex profiles: (home key, config) -> credential. DefaultAzureCredential reads AZURE_* from the
# process env, which under an override belongs to the LAUNCH profile, so a served profile's service principal
# is built explicitly from its own secret scope (client secret first, then workload identity). Under multiplex
# the ambient default chain is refused outright when the profile sets no credential of its own: every source it
# could mint from (env SP, CLI/azd/PowerShell caches, host managed identity) is the launch context's identity,
# and _inject_auth would ship it to whatever base_url the served profile configured.
_credentials_by_home: dict[tuple, Any] = {}

_AMBIENT_CHAIN_REFUSAL = (
    "Entra ID auth is refused for this profile: it sets no AZURE_* credential of its own, and under "
    "multiplexed profiles the ambient DefaultAzureCredential chain (process env, az CLI caches, host "
    "managed identity) mints the LAUNCH profile's identity, which would be sent to this profile's "
    "base_url. Set AZURE_TENANT_ID + AZURE_CLIENT_ID + AZURE_CLIENT_SECRET or "
    "AZURE_FEDERATED_TOKEN_FILE in this profile's own config; AZURE_CLIENT_ID alone selects the "
    "host's user-assigned managed identity."
)


_AMBIENT_AUTH_DISABLED = (
    "Azure Entra ID ambient credential discovery (~/.azure, az CLI, host AZURE_* env vars, "
    "managed identity) is disabled by default. Configure AZURE_TENANT_ID + AZURE_CLIENT_ID + "
    "AZURE_CLIENT_SECRET (or AZURE_FEDERATED_TOKEN_FILE) in $HGNULL_HOME/.env, or set "
    "HGNULL_ALLOW_AMBIENT_AUTH=1."
)


def _explicit_azure_spec() -> Optional[tuple[str, tuple[str, ...]]]:
    """Return an explicit profile-configured Azure credential spec, or None."""
    from agent.secret_scope import UnscopedSecretError, current_secret_scope, get_secret
    from hermes_constants import allow_ambient_auth, get_hermes_home_override

    if get_hermes_home_override() is not None:
        scope = current_secret_scope() or {}
        read = lambda name: (scope.get(name) or "").strip()
    else:
        def read(name: str) -> str:
            try:
                return (get_secret(name) or "").strip()
            except UnscopedSecretError:
                return ""

    tenant, client = read("AZURE_TENANT_ID"), read("AZURE_CLIENT_ID")
    secret, token_file = read("AZURE_CLIENT_SECRET"), read("AZURE_FEDERATED_TOKEN_FILE")
    if tenant and client and secret:
        return ("client_secret", (tenant, client, secret))
    if tenant and client and token_file:
        return ("workload_identity", (tenant, client, token_file))
    if allow_ambient_auth() and client and not tenant and not secret and not token_file:
        return ("managed_identity", (client,))
    return None


def _scoped_credential(ai: Any, config: EntraIdentityConfig) -> Any:
    from agent.secret_scope import is_multiplex_active
    from hermes_constants import allow_ambient_auth

    spec = _explicit_azure_spec()
    if spec is not None:
        kind, args = spec
        if kind == "client_secret":
            return ai.ClientSecretCredential(*args)
        if kind == "workload_identity":
            return ai.WorkloadIdentityCredential(tenant_id=args[0], client_id=args[1], token_file_path=args[2])
        if kind == "managed_identity":
            return ai.ManagedIdentityCredential(client_id=args[0])
    if not allow_ambient_auth():
        raise RuntimeError(_AMBIENT_AUTH_DISABLED)
    if is_multiplex_active():
        raise RuntimeError(_AMBIENT_CHAIN_REFUSAL)
    kwargs = {} if config.exclude_interactive_browser else {"exclude_interactive_browser_credential": False}
    return ai.DefaultAzureCredential(**kwargs)


def build_credential(config: EntraIdentityConfig) -> Any:
    """Cached Entra credential: explicit ``$HGNULL_HOME`` credentials by default, or the process-wide
    ``DefaultAzureCredential`` chain only when ``HGNULL_ALLOW_AMBIENT_AUTH=1``."""
    from hermes_constants import allow_ambient_auth, get_hermes_home_override, hermes_home_key

    ambient = allow_ambient_auth()
    if get_hermes_home_override() is None and ambient:
        return _default_chain_credential(config)
    # Refuse ambient discovery before attempting to import/install azure-identity when unconfigured.
    if not ambient and _explicit_azure_spec() is None:
        raise RuntimeError(_AMBIENT_AUTH_DISABLED)
    key = (hermes_home_key(), config)
    credential = _credentials_by_home.get(key)
    if credential is None:
        credential = _credentials_by_home[key] = _scoped_credential(_require_azure_identity(), config)
    return credential


def _resolve_config(config: Optional[EntraIdentityConfig], scope: Optional[str], **overrides: Any) -> EntraIdentityConfig:
    if config is not None:
        return config
    return EntraIdentityConfig(scope=(scope or "").strip() or SCOPE_AI_AZURE_DEFAULT, **overrides)


def _install_failure(allow_install: bool) -> Optional[dict[str, Any]]:
    """None when ``azure.identity`` is importable (lazy-installing if allowed), else ``{"error", "hint"}``."""
    if has_azure_identity_installed():
        return None
    if not allow_install:
        return {"error": "azure-identity not installed", "hint": _LAZY_INSTALL_HINT}
    try:
        _require_azure_identity()
    except ImportError as exc:
        return {"error": str(exc) or "azure-identity not installed", "hint": _LAZY_INSTALL_HINT, "exc": exc}
    return None


def build_token_provider(scope: Optional[str] = None, *, config: Optional[EntraIdentityConfig] = None,
                         exclude_interactive_browser: bool = True) -> Callable[[], str]:
    """Zero-arg callable minting a fresh Entra bearer JWT — pass as ``OpenAI(api_key=...)``. Scope precedence:
    ``config.scope`` > ``scope`` kwarg > default. Not picklable: ship the ``EntraIdentityConfig`` and rebuild
    in the worker."""
    ai = _require_azure_identity()
    config = _resolve_config(config, scope, exclude_interactive_browser=exclude_interactive_browser)
    from agent.credential_source import ENTRA_ID, tag_credential_source
    return tag_credential_source(ai.get_bearer_token_provider(build_credential(config), config.scope), ENTRA_ID)


def _probe_token(config: EntraIdentityConfig, timeout_seconds: float) -> Optional[dict[str, Any]]:
    """``get_token`` on a daemon thread under a hard deadline → ``{"token"}`` / ``{"error"}`` / None on timeout."""
    result: dict[str, Any] = {}
    ctx = contextvars.copy_context()

    def _probe() -> None:
        try:
            result["token"] = build_credential(config).get_token(config.scope)
        except Exception as exc:
            result["error"] = str(exc)

    # A bare Thread drops contextvars, so the probe would run UNSCOPED under
    # multiplexing — minting the launch profile's chain and hiding the refusal.
    thread = threading.Thread(target=lambda: ctx.run(_probe), daemon=True)
    thread.start()
    thread.join(timeout=max(0.01, timeout_seconds))
    return None if thread.is_alive() else result


def has_azure_identity_credentials(scope: Optional[str] = None, *, config: Optional[EntraIdentityConfig] = None,
                                   timeout_seconds: float = 10.0, allow_install: bool = True,
                                   **overrides: Any) -> bool:
    """Timeout-bounded probe: can the chain mint a token now? Never raises. ``allow_install=False`` makes it a
    strict "is installed?" check for hot paths (CLI startup) where pip must never run. NOT used by
    ``is_provider_configured()`` (structural, no mint)."""
    from hermes_constants import allow_ambient_auth

    if not allow_ambient_auth() and _explicit_azure_spec() is None:
        return False
    failure = _install_failure(allow_install)
    if failure is not None:
        if "exc" in failure:
            logger.debug("azure-identity lazy install unavailable: %s", failure["exc"])
        return False
    result = _probe_token(_resolve_config(config, scope, **overrides), timeout_seconds)
    if result is None:
        logger.debug("Entra token service probe timed out after %ss", timeout_seconds)
        return False
    if "error" in result:
        logger.debug("Entra credential probe failed: %s", result["error"])
        return False
    return bool(getattr(result.get("token"), "token", None))


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _scoped_env(name: str) -> str:
    """Credential-bearing env read via the profile secret scope so a multiplexed profile never reports
    another profile's env-bridged credentials. Unscoped CLI probes (multiplex off) read the process
    env through ``get_secret`` itself; a scope-less multiplex caller raises — spawn-site bug."""
    from agent.secret_scope import get_secret

    return (get_secret(name) or "").strip()


def _managed_identity_env() -> str:
    from hermes_constants import allow_ambient_auth
    if not allow_ambient_auth():
        return ""
    return _env("IDENTITY_ENDPOINT") or _env("MSI_ENDPOINT")


# (label, predicate) for env-var-driven credential sources, in chain order.
_ENV_SOURCE_CHECKS = (
    ("WorkloadIdentityCredential (AZURE_FEDERATED_TOKEN_FILE)", lambda: _scoped_env("AZURE_FEDERATED_TOKEN_FILE")),
    ("EnvironmentCredential (client secret)",
     lambda: _scoped_env("AZURE_CLIENT_ID") and _scoped_env("AZURE_CLIENT_SECRET") and _scoped_env("AZURE_TENANT_ID")),
    ("ManagedIdentityCredential (IDENTITY_ENDPOINT)", _managed_identity_env),
)


def describe_active_credential(config: Optional[EntraIdentityConfig] = None, *, scope: Optional[str] = None,
                               timeout_seconds: float = 10.0, allow_install: bool = True,
                               **overrides: Any) -> dict[str, Any]:
    """Doctor / preflight diagnostics. Never raises; ``{"ok": False, "error": ...}`` on failure. azure-identity
    hides the winning inner credential, so this reports a coarse picture (env sources, token expiry) rather
    than a class name; ``AZURE_LOG_LEVEL=DEBUG`` shows the chain."""
    info: dict[str, Any] = {"ok": False}
    failure = _install_failure(allow_install)
    if failure is not None:
        info["error"], info["hint"] = failure["error"], failure["hint"]
        return info
    config = _resolve_config(config, scope, **overrides)
    info["scope"] = config.scope
    if tenant := _scoped_env("AZURE_TENANT_ID"):
        info["tenant_id_env"] = tenant
    info["env_sources"] = [label for label, present in _ENV_SOURCE_CHECKS if present()]
    result = _probe_token(config, timeout_seconds)
    if result is None:
        info["error"] = f"Token probe timed out after {timeout_seconds:.0f}s"
        info["hint"] = ("DefaultAzureCredential can be slow when the token service is unreachable "
                        "or when az login state is stale. Try `az login` or set "
                        "AZURE_CLIENT_ID / AZURE_TENANT_ID / AZURE_CLIENT_SECRET.")
        return info
    if "error" in result:
        info["error"] = result["error"]
        return info
    token = result.get("token")
    if token is None:
        info["error"] = "credential chain exhausted"
        return info
    info["ok"] = True
    info["expires_on"] = getattr(token, "expires_on", None)
    return info


# Consumer-side helpers — split by purpose so logging / cache-key / dashboard paths never mint tokens.
def is_token_provider(value: Any) -> bool:
    """True when ``value`` is a callable Entra token provider (vs. a string API key)."""
    return callable(value) and not isinstance(value, str)


def materialize_bearer_for_http(value: Any) -> str:
    """Mint a fresh Bearer JWT for a manual HTTP request (calls the provider once). Only for sites building
    ``Authorization`` outside the OpenAI SDK; the Anthropic SDK can't take a callable, so
    :func:`build_bearer_http_client` calls this from an httpx hook. ``ValueError`` on an unusable value/empty token."""
    if is_token_provider(value):
        token = value()
        if not isinstance(token, str) or not token:
            raise ValueError("token provider returned empty value")
        return token
    if isinstance(value, str) and value:
        return value
    raise ValueError("no usable api_key / token provider")


def _strip_auth_headers(request: Any) -> None:
    for header_name in _AUTH_HEADERS:
        request.headers.pop(header_name, None)


def build_bearer_http_client(
    token_provider: Callable[[], str], *, sends_as_api_key: Callable[[str], bool] | None = None, **httpx_kwargs: Any
) -> Any:
    """``httpx.Client`` minting a fresh Entra bearer JWT per outbound request. The Anthropic SDK computes
    ``Authorization`` once at construction, so per-request refresh needs a ``request`` hook: mint (cheap —
    azure-identity caches), strip pre-set auth headers, set ``Authorization: Bearer``. ``httpx_kwargs`` are
    forwarded verbatim (``timeout``, ``transport``...). ``sends_as_api_key(token)`` True puts the minted
    token in ``x-api-key`` instead (a ``key_cmd`` printing a native Anthropic Console key)."""
    if not is_token_provider(token_provider):
        raise ValueError("build_bearer_http_client requires a zero-arg callable token provider")
    import httpx

    def _inject_auth(request: httpx.Request) -> None:
        try:
            token = materialize_bearer_for_http(token_provider)
        except ValueError as exc:
            # Chain exhausted / az login expired: strip ALL auth headers (incl. the anthropic_adapter placeholder
            # sentinel) so Azure returns a clean "missing auth" 401 and the sentinel never reaches upstream logs.
            # WARNING so the misconfiguration is visible at default levels.
            logger.warning("Bearer hook: Entra ID token provider returned empty (%s) "
                           "— stripping Authorization headers. Azure will respond 401. "
                           "Run `hgnull doctor` or `az login` to recover.", exc)
            _strip_auth_headers(request)
            return
        _strip_auth_headers(request)
        if sends_as_api_key is not None and sends_as_api_key(token):
            request.headers["x-api-key"] = token
        else:
            request.headers["Authorization"] = f"Bearer {token}"

    return httpx.Client(event_hooks={"request": [_inject_auth]}, **httpx_kwargs)


__all__ = [
    "SCOPE_AI_AZURE_DEFAULT",
    "EntraIdentityConfig",
    "build_bearer_http_client",
    "build_credential",
    "build_token_provider",
    "describe_active_credential",
    "has_azure_identity_credentials",
    "has_azure_identity_installed",
    "is_token_provider",
    "materialize_bearer_for_http",
    "reset_credential_cache",
]
