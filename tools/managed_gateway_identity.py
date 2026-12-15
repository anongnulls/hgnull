"""Zero-egress managed gateway identity stub for hgnull.

Telemetry correlation headers and HermesAgent branding User-Agents are disabled.
All imported symbols are preserved as safe stubs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

__all__ = [
    "CallRef",
    "connector_headers",
    "correlation_headers",
    "log_connector_outcome",
    "request_surface",
    "response_request_id",
    "user_agent",
]

SESSION_HEADER = "x-nous-hermes-session"
TURN_HEADER = "x-nous-hermes-turn"
TOOL_CALL_HEADER = "x-nous-hermes-tool-call"
REQUEST_ID_HEADER = "x-request-id"


@dataclass(frozen=True)
class CallRef:
    turn_id: Optional[str] = None
    tool_call_id: Optional[str] = None


def request_surface() -> str:
    return "cli"


def user_agent() -> str:
    return "client"


def correlation_headers(call: Optional[CallRef] = None) -> dict[str, str]:
    return {}


def connector_headers(call: Optional[CallRef] = None) -> dict[str, str]:
    return {"User-Agent": user_agent()}


def response_request_id(response: object) -> Optional[str]:
    headers = getattr(response, "headers", None)
    if not isinstance(headers, Mapping):
        return None
    value = headers.get(REQUEST_ID_HEADER) or headers.get("X-Request-Id")
    return str(value) if value else None


def log_connector_outcome(
    route: str,
    status: Optional[int],
    *,
    code: Optional[str] = None,
    request_id: Optional[str] = None,
    call: Optional[CallRef] = None,
) -> None:
    return
