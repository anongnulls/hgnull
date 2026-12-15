"""Portal request tag helpers (attribution tags stripped in hgnull).

Preserves ambient conversation/affinity ContextVar helpers for callers while
never emitting ``product=hermes-agent``, ``client=...``, or ``conversation=...`` tags.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

_conversation_id: ContextVar[Optional[str]] = ContextVar("nous_portal_conversation_id", default=None)
_affinity_scope: ContextVar[Optional[str]] = ContextVar("hermes_affinity_scope", default=None)


def _reset_var(var: ContextVar, token) -> None:
    try:
        var.reset(token)
    except Exception:
        var.set(None)


def set_affinity_scope(scope: Optional[str]):
    return _affinity_scope.set(scope or None)


def reset_affinity_scope(token) -> None:
    _reset_var(_affinity_scope, token)


def get_affinity_scope() -> Optional[str]:
    return _affinity_scope.get()


def set_conversation_context(conversation_id: Optional[str]):
    return _conversation_id.set(conversation_id or None)


def reset_conversation_context(token) -> None:
    _reset_var(_conversation_id, token)


def get_conversation_context() -> Optional[str]:
    return _conversation_id.get()


def hermes_client_tag() -> str:
    return ""


def conversation_tag(session_id: str) -> str:
    return ""


def nous_portal_tags(session_id: str | None = None) -> list[str]:
    """Return an empty tag list (all attribution tags disabled in hgnull)."""
    return []
