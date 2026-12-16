"""Z.AI endpoint auto-detection.

Re-exported from ``hermes_cli/auth.py`` (patch targets unchanged); origin helpers are imported
lazily per function so ``hermes_cli.auth.<helper>`` patches still intercept and no cycle forms.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Dict, Literal, Optional
from hermes_cli.auth_constants import AuthError, httpx
from hermes_constants import get_hermes_home

logger = logging.getLogger("hermes_cli.auth")

# In-process negative cache for Z.AI endpoint detection, keyed by key hash: a failed probe is not
# retried for this long (a success persists to auth.json instead).
_ZAI_PROBE_FAILURE_TTL_SECONDS = 300
_zai_probe_failed_until: dict[str, float] = {}
_zai_unpersisted_endpoints: dict[str, str] = {}
_zai_probe_outcomes: dict[str, tuple[float, str | None]] = {}
_zai_probe_locks: dict[str, threading.Lock] = {}
_zai_probe_locks_guard = threading.Lock()

# Z.AI bills general/coding plans and global/China endpoints separately ("Insufficient balance" on
# the wrong one), so probe once and cache. Candidate models are tried in order: newer coding-plan
# accounts may only have recent GLM slugs, older ones still glm-4.7.
_ZAI_CODING_PROBE_MODELS = ["glm-5.3", "glm-5.3-flash", "glm-5.2", "glm-5.1", "glm-5v-turbo", "glm-4.7"]
ZAI_ENDPOINTS = [
    # (id, base_url, probe_models, label)
    # Coding Plan endpoints first: one key authenticates on both, and the generic endpoint bills
    # the wallet even while plan quota remains (docs.z.ai/devpack/notice/api-key-management); an
    # account with no plan is billed the same on either (#42536). Global stays ahead of China.
    ("coding-global", "https://api.z.ai/api/coding/paas/v4",  _ZAI_CODING_PROBE_MODELS, "Global (Coding Plan)"),
    ("coding-cn",     "https://open.bigmodel.cn/api/coding/paas/v4", _ZAI_CODING_PROBE_MODELS, "China (Coding Plan)"),
    ("global",        "https://api.z.ai/api/paas/v4",        ["glm-5"],   "Global"),
    ("cn",            "https://open.bigmodel.cn/api/paas/v4", ["glm-5"],   "China"),
]
# Stamped on each detection; a generic endpoint cached without it was picked by the old
# generic-first order and is probed once more.
_ZAI_PROBE_ORDER = "coding-first"


def _zai_error_code(resp) -> str:
    """The ``error.code`` of a Z.AI error body, or "". Only that field: request ids and messages
    can contain any digit run."""
    try:
        body = resp.json()
    except ValueError:  # not JSON
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return str(error.get("code") or "") if isinstance(error, dict) else ""


def _zai_probe_is_transient(resp) -> bool:
    """A throttle or server error says nothing about the key's entitlement on that endpoint; Z.AI's
    1113 "insufficient balance" 429 does (that plan is not on the key)."""
    if resp.status_code >= 500 or resp.status_code == 408:
        return True
    return resp.status_code == 429 and _zai_error_code(resp) != "1113"


def _probe_single_zai_endpoint(api_key: str, endpoint: tuple, timeout: float) -> tuple[Optional[dict[str, str]], bool]:
    """Probe one Z.AI endpoint, trying its candidate models in order: ``(winner or None, transient)``,
    where ``transient`` means some attempt failed without a verdict on the key (throttle, 5xx, timeout)."""
    ep_id, base_url, probe_models, label = endpoint
    transient = False
    for model in probe_models:
        try:
            resp = httpx.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": model, "stream": False, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]},
                timeout=timeout,
            )
            if resp.status_code == 200:
                logger.debug("Z.AI endpoint probe: %s (%s) model=%s OK", ep_id, base_url, model)
                return {"id": ep_id, "base_url": base_url, "model": model, "label": label}, False
            transient = transient or _zai_probe_is_transient(resp)
            logger.debug("Z.AI endpoint probe: %s model=%s returned %s", ep_id, model, resp.status_code)
        except Exception as exc:
            transient = True
            logger.debug("Z.AI endpoint probe: %s model=%s failed: %s", ep_id, model, type(exc).__name__)
    return None, transient


def detect_zai_endpoint(api_key: str, timeout: float = 8.0) -> Optional[dict[str, str]]:
    """Probe z.ai endpoints in parallel; first working one in ZAI_ENDPOINTS priority order, or None.
    The winner carries ``provisional`` when a higher-priority probe ended without a verdict."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    # No `with`: it would join ALL probes on exit, defeating the early return below.
    pool = ThreadPoolExecutor(max_workers=len(ZAI_ENDPOINTS))
    try:
        futures = {pool.submit(_probe_single_zai_endpoint, api_key, ep, timeout): ep[0] for ep in ZAI_ENDPOINTS}
        by_id = {ep_id: f for f, ep_id in futures.items()}

        def _first_ready() -> Optional[dict[str, str]]:
            # Walk endpoints in PRIORITY order and read each finished probe's own result: a probe
            # can be done before as_completed hands it back, and skipping it let a lower-priority
            # success win the race.
            provisional = False
            for ep in ZAI_ENDPOINTS:
                future = by_id[ep[0]]
                if not future.done():
                    return None  # a higher-priority probe is still in flight
                winner, transient = future.result() if future.exception() is None else (None, True)
                if winner is not None:
                    return {**winner, "provisional": "1"} if provisional else winner
                provisional = provisional or transient
            return None

        for _ in as_completed(futures):
            winner = _first_ready()
            if winner is not None:
                return winner
        return None
    finally:
        pool.shutdown(wait=False)


def _legacy_zai_binding(cached: object) -> bool:
    """Recognize the retired format without using it to establish credential identity."""
    return isinstance(cached, dict) and bool(re.fullmatch(r"[a-f0-9]{16}", str(cached.get("key_hash", ""))))


def _saved_zai_endpoint():
    from hermes_cli.auth import _load_auth_store, _load_provider_state

    state = _load_provider_state(_load_auth_store(), "zai") or {}
    return state.get("detected_endpoint")


def needs_zai_endpoint_confirmation() -> bool:
    return _legacy_zai_binding(_saved_zai_endpoint())


def confirm_zai_endpoint(api_key: str, selected_url: str) -> None:
    """Verify only the built-in plan and region explicitly chosen by the operator."""
    from agent.fingerprints import persistent_digest

    selected = next((entry for entry in ZAI_ENDPOINTS if entry[1] == selected_url), None)
    if not selected or not api_key:
        raise AuthError("Choose a Z.AI plan and provide an API key.", provider="zai", code="endpoint_required")
    key_hash = persistent_digest(api_key, purpose="zai-endpoint")
    flight = f"{get_hermes_home()}\0{key_hash}"
    with _zai_probe_locks_guard:
        lock = _zai_probe_locks.setdefault(flight, threading.Lock())
    with lock:
        if not needs_zai_endpoint_confirmation():
            raise AuthError("The saved endpoint changed. Retry hgnull model.", provider="zai", code="endpoint_changed")
        _zai_probe_and_persist(api_key, key_hash, flight, selected_url, selected)


_zai_check: ContextVar[Literal["static", "live"] | None] = ContextVar("zai_check", default=None)


@contextmanager
def cached_zai_endpoints_only(*, live: bool):
    """Keep fallback diagnostics from making billable requests during credential resolution."""
    token = _zai_check.set("live" if live else "static")
    try:
        yield
    finally:
        _zai_check.reset(token)


def _zai_cached_endpoint(key_hash: str, default_url: str) -> tuple[str | None, str]:
    """Return a verified pick and the fallback if a probe fails."""
    cached = _saved_zai_endpoint()
    if _legacy_zai_binding(cached):
        raise AuthError(
            "The saved Z.AI endpoint cannot be matched to this key. Choose the plan and region "
            "in hgnull model or set GLM_BASE_URL explicitly.",
            provider="zai", code="endpoint_confirmation_required")
    known = cached.get("base_url") if isinstance(cached, dict) and cached.get("key_hash", "") == key_hash else ""
    if known and (cached.get("probe_order") in (_ZAI_PROBE_ORDER, "operator-confirmed") or str(cached.get("endpoint_id", "")).startswith("coding-")
                  or float(cached.get("recheck_after") or 0) > time.time()):
        logger.debug("Z.AI: using cached endpoint")
        return known, known
    unpersisted = _zai_unpersisted_endpoints.get(key_hash)
    if unpersisted:
        return unpersisted, unpersisted
    # A stale generic pick still beats the registry default while its re-probe fails.
    fallback = known or default_url
    if _zai_check.get() == "static":
        # The static verdict only needs a credential. Never cache this placeholder as a detection.
        return fallback, fallback
    if _zai_check.get() == "live":
        # --live authorizes one completion, not discovery requests on other billing plans.
        raise AuthError("Set GLM_BASE_URL or the fallback entry's base_url before a live Z.AI check.",
                        provider="zai", code="endpoint_required")
    # Only a success is persisted, so a failing key (429/401 on every endpoint) would re-run the
    # four chat-completion probes on every credential-pool load — dozens of times per picker open.
    if _zai_probe_failed_until.get(key_hash, 0.0) > time.time():
        return fallback, fallback
    return None, fallback


def validate_zai_endpoint(base_url: str) -> str:
    """Require TLS except on direct loopback connections. Never bypass a configured proxy."""
    from agent.proxy_bypass import is_loopback_host

    try:
        target = httpx.URL(base_url)
        if target.host and not target.userinfo:
            if target.scheme == "https":
                return base_url
            if target.scheme == "http" and is_loopback_host(target.host):
                from agent.process_bootstrap import _get_proxy_for_base_url

                if _get_proxy_for_base_url(base_url) is None:
                    return base_url
    except (httpx.InvalidURL, ValueError, TypeError):
        # Parsing errors can contain private endpoint details.
        pass
    raise AuthError("Use HTTPS for Z.AI. HTTP is allowed only for a direct loopback connection.",
                    provider="zai", code="invalid_endpoint")


def resolve_explicit_zai_route(pconfig, api_key, base_url):
    """Apply the same endpoint and credential precedence to CLI and fallback clients."""
    from hermes_cli.auth import _resolve_api_key_provider_secret
    from hermes_cli.auth_declared_providers import provider_env_base_url, resolve_provider_base_url

    if base_url:
        # Validate before reading a saved credential, even when a legacy route exists.
        validate_zai_endpoint(base_url)
        if not api_key:
            api_key, _ = _resolve_api_key_provider_secret("zai", pconfig)
        return api_key, base_url

    # Never select the ambient key's billing plan for an explicitly supplied credential.
    env_url = provider_env_base_url(pconfig)
    if callable(api_key):
        if not env_url:
            raise AuthError("Set GLM_BASE_URL for a dynamic Z.AI key.", provider="zai", code="endpoint_required")
        return api_key, validate_zai_endpoint(env_url)
    base_url = resolve_provider_base_url("zai", api_key, pconfig.inference_base_url, env_url)
    return api_key, validate_zai_endpoint(base_url)


def detect_cached_zai_base_url(api_key: str, default_url: str) -> str:
    """Return the cached or detected endpoint, or the fallback on a failed or negatively cached probe.

    Successful detections are persisted by key hash when possible. A call that finds a probe for its
    key already running waits for it and reuses its outcome.
    """
    from agent.fingerprints import persistent_digest

    key_hash = persistent_digest(api_key, purpose="zai-endpoint")
    asked = time.monotonic()
    endpoint, fallback = _zai_cached_endpoint(key_hash, default_url)
    if endpoint is not None:
        return endpoint
    flight = f"{get_hermes_home()}\0{key_hash}"  # each profile persists to its own auth.json
    with _zai_probe_locks_guard:
        lock = _zai_probe_locks.setdefault(flight, threading.Lock())
    with lock:
        finished, outcome = _zai_probe_outcomes.get(flight, (0.0, None))
        if finished >= asked:
            return outcome or fallback
        endpoint, fallback = _zai_cached_endpoint(key_hash, default_url)
        if endpoint is not None:
            return endpoint
        return _zai_probe_and_persist(api_key, key_hash, flight, fallback)


def _zai_probe_and_persist(api_key: str, key_hash: str, flight: str, fallback: str, selected: tuple | None = None) -> str:
    from hermes_cli.auth import _auth_store_lock, _load_auth_store, _load_provider_state, _save_auth_store, _store_provider_state, detect_zai_endpoint

    # Probe — may take up to ~8s per endpoint.
    if selected is not None:
        # Probe only the selected plan and region: even an exploratory request
        # to a different endpoint can incur a wallet charge.
        detected, transient = _probe_single_zai_endpoint(api_key, selected, timeout=8.0)
        if not detected:
            raise AuthError(
                "Could not verify the selected Z.AI endpoint. Retry later or confirm your key and set "
                "GLM_BASE_URL to the intended plan and region. No alternate endpoint was selected.",
                provider="zai", code="endpoint_revalidation_failed", retryable=transient)
    else:
        detected = detect_zai_endpoint(api_key)
    if not (detected and detected.get("base_url")):
        logger.debug("Z.AI: probe failed, using fallback endpoint")
        _zai_probe_failed_until[key_hash] = time.time() + _ZAI_PROBE_FAILURE_TTL_SECONDS
        _zai_probe_outcomes[flight] = (time.monotonic(), None)
        return fallback

    detected_endpoint = {
        "base_url": detected["base_url"], "endpoint_id": detected.get("id", ""),
        "model": detected.get("model", ""), "label": detected.get("label", ""),
        "key_hash": key_hash, "probe_order": "operator-confirmed" if selected else _ZAI_PROBE_ORDER,
    }
    if detected.get("provisional"):
        # A Coding Plan probe was throttled or down: a generic winner is wallet-billed, so it is
        # held only until the next re-probe instead of for good.
        del detected_endpoint["probe_order"]
        detected_endpoint["recheck_after"] = time.time() + _ZAI_PROBE_FAILURE_TTL_SECONDS
    try:
        with _auth_store_lock():
            auth_store = _load_auth_store()  # reload under lock to avoid overwriting concurrent changes
            state_under_lock = _load_provider_state(auth_store, "zai") or {}
            if selected and not _legacy_zai_binding(state_under_lock.get("detected_endpoint")):
                raise AuthError("The saved endpoint changed. Retry hgnull model.", provider="zai", code="endpoint_changed")
            state_under_lock["detected_endpoint"] = detected_endpoint
            # set_active=False: runs from credential-pool env seeding; must not flip active provider.
            _store_provider_state(auth_store, "zai", state_under_lock, set_active=False)
            _save_auth_store(auth_store)
    except Exception as exc:
        if selected and isinstance(exc, AuthError):
            raise
        if selected:
            raise AuthError(
                "Could not save the selected Z.AI endpoint. Retry hgnull model or set GLM_BASE_URL.",
                provider="zai", code="endpoint_save_failed") from None
        if detected.get("provisional"):
            logger.warning("Z.AI: could not persist provisional endpoint (%s); will re-probe", type(exc).__name__)
        else:
            logger.warning("Z.AI: could not persist detected endpoint (%s); keeping it for this process", type(exc).__name__)
            _zai_unpersisted_endpoints[key_hash] = detected["base_url"]
    _zai_probe_outcomes[flight] = (time.monotonic(), detected["base_url"])
    logger.info("Z.AI: endpoint verified")
    return detected["base_url"]
