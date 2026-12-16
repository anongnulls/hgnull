"""Which profile a memory-provider call or hook belongs to (#140058).

On a multiplexed gateway every served profile's turns run in one process. Each agent's manager owns
its own provider instance, bound by ``initialize_all`` to one profile home; the provider-side half of
the rule is the multiplexing contract in ``agent/memory_provider.py``. The manager's half lives here:

- a tool call or lifecycle hook runs only when the caller explicitly names the profile the manager was
  initialized for (the context's HGNULL_HOME override, or the home its secret scope was built for).
  On a multiplexed process a caller that names no profile is refused, never resolved to the process's
  own profile; a single-profile process falls back to its home as before;
- one provider instance serves one profile: a plugin that hands several agents the same instance is
  refused for every profile after the first, instead of being rebound to it.

Refusals log a fixed reason code and operation without profile homes or plugin-supplied names.
The model and chat see a generic refusal.
"""

from __future__ import annotations

import logging
import threading
import weakref
from typing import Any, Callable, Optional


logger = logging.getLogger(__name__)

CALLER_PROFILE_REFUSAL = "memory_caller_profile_unresolved"
SHARED_INSTANCE_REFUSAL = "memory_provider_instance_shared"

# id(provider) -> (weak reference to that very instance, profile home key). Keyed by identity, never
# by the provider's own __hash__/__eq__: an unhashable or value-equal provider is still tracked.
_claims: dict[int, tuple[weakref.ref, str]] = {}
_claims_lock = threading.RLock()  # reentrant: a weakref callback can fire from GC inside the lock
# A no-weakref provider is kept alive by its managers. Weak manager refs keep its home
# claim until the last live manager is gone, without pinning the provider itself.
_no_weakref_claims: dict[int, tuple[str, list[weakref.ref]]] = {}


def refused_tool_message(tool_name: str) -> str:
    """What the model/chat sees for a refused memory tool call: no check name, no home paths."""
    return f"Memory tool '{tool_name}' refused. Ask the operator to check `hgnull logs errors`."


def _home_key(home: Any) -> Optional[str]:
    if not home:
        return None
    from hermes_constants import hermes_home_key
    try:
        return hermes_home_key(home)
    except (OSError, RuntimeError, ValueError):  # unresolvable path: no key, so the call is refused
        return None


def _explicit_caller_home() -> Optional[str]:
    """The profile the caller's context names: its HGNULL_HOME override, else the home its secret
    scope was built for. None when the context names no profile (``get_hermes_home()`` would only fall
    back to the process home, which proves nothing on a multiplexed process)."""
    from agent.secret_scope import current_secret_scope_home
    from hermes_constants import get_hermes_home_override
    return get_hermes_home_override() or current_secret_scope_home()


_HOOK_LABELS = (
    "hook sync_turn", "hook queue_prefetch", "hook prefetch", "hook on_turn_start",
    "hook on_session_end", "hook on_session_switch", "hook session_boundary",
    "hook on_pre_compress", "hook on_memory_write", "hook on_delegation",
)
_REFUSAL_REASONS = ("missing_caller", "missing_binding", "profile_mismatch")


def _refuse(label: str, reason: str, multiplexed: bool) -> None:
    operation = next((name for name in _HOOK_LABELS if name == label), "tool")
    code = next((item for item in _REFUSAL_REASONS if item == reason), "unknown")
    logger.warning("Memory access refused for %s (%s, reason=%s, multiplexed=%s)",
                   operation, CALLER_PROFILE_REFUSAL, code, multiplexed is True)


def bound_scope(hermes_home: Any, agent_identity: Any = None) -> dict[str, Any]:
    """What ``initialize_all`` records for ``caller_scope``: the bound home's key is resolved once
    here, so each call only resolves the caller's."""
    return {"hermes_home": hermes_home, "agent_identity": agent_identity, "home_key": _home_key(hermes_home)}


def caller_scope(bound: Optional[dict[str, Any]], label: str) -> Optional[dict[str, Any]]:
    """Provider kwargs naming the calling profile, or None when the call/hook must be refused.

    ``bound`` is what ``initialize_all`` recorded (``bound_scope``); ``label`` names the call in the
    log (``tool <name>`` / ``hook <name>``)."""
    from agent.secret_scope import is_multiplex_active
    bound = bound or {}
    bound_home = bound.get("hermes_home")
    multiplexed = is_multiplex_active()
    caller_home = _explicit_caller_home()
    if caller_home is None:
        if multiplexed:
            _refuse(label, "missing_caller", multiplexed)
            return None
        from hermes_constants import get_hermes_home
        caller_home = str(get_hermes_home())  # single-profile process: its own home is the only one
    if not bound_home:
        if multiplexed:
            _refuse(label, "missing_binding", multiplexed)
            return None
        return {"hermes_home": str(caller_home)}
    caller_key = _home_key(caller_home)
    if caller_key is None or caller_key != (bound.get("home_key") or _home_key(bound_home)):
        _refuse(label, "profile_mismatch", multiplexed)
        return None
    scope: dict[str, Any] = {"hermes_home": str(bound_home)}
    if bound.get("agent_identity"):
        scope["agent_identity"] = bound["agent_identity"]
    return scope


def _forget(pid: int, ref: weakref.ref) -> None:
    # Only this dead instance's own entry: once it is collected its id() can be reused by a new
    # provider whose claim already replaced the entry, and that claim must survive.
    with _claims_lock:
        if _claims.get(pid, (None,))[0] is ref:
            del _claims[pid]


def _forget_no_weakref(pid: int, dead: weakref.ref) -> None:
    with _claims_lock:
        entry = _no_weakref_claims.get(pid)
        if entry is None or not any(ref is dead for ref in entry[1]):
            return
        live = [ref for ref in entry[1] if ref is not dead and ref() is not None]
        if live:
            _no_weakref_claims[pid] = (entry[0], live)
        else:
            del _no_weakref_claims[pid]


def claim_instance(provider: Any, home: Any, *, manager: Any = None) -> bool:
    """Record that ``provider`` (the instance) is bound to ``home``. False when another profile
    already bound this same live instance — whatever the multiplex flag says (#146293).
    No-weakref instances can be tracked through a live manager that holds them.

    Rebinding was only ever guarded on the multiplex flag, so a multi-profile host with
    multiplexing off (WebUI, desktop, an embedding app) silently re-pointed an instance another
    live agent was still using: cross-profile memory reads/writes with nothing logged. A
    single-profile process names the same home on every claim, so it is unaffected."""
    from agent.secret_scope import is_multiplex_active
    key = _home_key(home) or str(home)
    multiplexed = is_multiplex_active()
    pid = id(provider)
    with _claims_lock:
        entry = _claims.get(pid)
        owner = entry[1] if entry is not None and entry[0]() is provider else None
        if owner is not None and owner != key:
            logger.warning("Memory provider refused (%s, reason=%s)", SHARED_INSTANCE_REFUSAL, "profile_mismatch")
            return False
        try:
            ref = weakref.ref(provider, lambda dead, pid=pid: _forget(pid, dead))
        except TypeError:
            if multiplexed:
                logger.warning("Memory provider refused (%s, reason=%s)", SHARED_INSTANCE_REFUSAL, "untrackable_instance")
                return False
            # In non-multiplexed hosts, a manager can anchor a claim even when the
            # provider has no weakref slot. This also covers hosts serving multiple homes.
            if manager is not None:
                previous = _no_weakref_claims.get(pid)
                live = [ref for ref in previous[1] if ref() is not None] if previous else []
                if previous is not None and live and previous[0] != key:
                    logger.warning("Memory provider refused (%s, reason=%s)", SHARED_INSTANCE_REFUSAL, "profile_mismatch")
                    return False
                ref = weakref.ref(manager, lambda dead, pid=pid: _forget_no_weakref(pid, dead))
                _no_weakref_claims[pid] = (key, [*live, ref])
            # Preserve the historical direct-call fallback without an owning manager.
            return True
        _claims[pid] = (ref, key)
    return True


def serves_caller(provider: Any, label: str) -> bool:
    """False when ``provider`` (the instance) is bound to a profile other than the caller's: a
    profile whose manager was refused this instance must get no service from it on any other
    route either (the tools its plugin registered through ``ctx``), never the owner's store (#147659).
    An instance nobody has claimed yet is not refused here; its manager's own checks still run."""
    pid = id(provider)
    with _claims_lock:
        entry = _claims.get(pid)
        owner = entry[1] if entry is not None and entry[0]() is provider else None
    if owner is None:
        return True
    from agent.secret_scope import is_multiplex_active
    from hermes_constants import get_hermes_home
    multiplexed = is_multiplex_active()
    caller_home = _explicit_caller_home()
    if caller_home is None and multiplexed:
        _refuse(label, "missing_caller", multiplexed)
        return False
    caller_home = caller_home or str(get_hermes_home())
    if _home_key(caller_home) == owner:
        return True
    _refuse(label, "profile_mismatch", multiplexed)
    return False


def in_owner_home(bound: Optional[dict[str, Any]], fn: Callable[[], Any]) -> Callable[[], Any]:
    """``fn`` run under the owning profile's HGNULL_HOME override, set explicitly: a background
    worker must not depend on the submitter's context having carried it."""
    home = (bound or {}).get("hermes_home")
    if not home:
        return fn

    def _run() -> Any:
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
        token = set_hermes_home_override(str(home))
        try:
            return fn()
        finally:
            reset_hermes_home_override(token)
    return _run
