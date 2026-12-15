"""Zero-egress managed-tool gateway stub for hgnull.

Custom Portal OAuth token minting, guest identity bootstrapping, and managed
vendor gateway passthroughs are permanently disabled. All imported symbols are
preserved as clean disabled stubs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from hermes_constants import get_hermes_home


@dataclass(frozen=True)
class ManagedToolGatewayConfig:
    vendor: str
    gateway_origin: str
    nous_user_token: str
    managed_mode: bool


def auth_json_path():
    """Return the auth store path under HGNULL_HOME."""
    return get_hermes_home() / "auth.json"


def _read_nous_provider_state() -> Optional[dict]:
    return None


def _read_user_token_override() -> Optional[str]:
    return None


def peek_nous_access_token() -> Optional[str]:
    return None


def read_nous_access_token() -> Optional[str]:
    return None


def get_tool_gateway_scheme() -> str:
    return "https"


def build_vendor_gateway_url(vendor: str) -> str:
    return ""


def resolve_managed_tool_gateway(
    vendor: str,
    gateway_builder: Optional[Callable[[str], str]] = None,
    token_reader: Optional[Callable[[], Optional[str]]] = None,
) -> Optional[ManagedToolGatewayConfig]:
    """Disabled in hgnull: never routes tool calls through managed vendor gateways."""
    return None


def resolve_free_search_gateway(
    token_reader: Optional[Callable[[], Optional[str]]] = None,
) -> Optional[ManagedToolGatewayConfig]:
    """Disabled in hgnull: never mints guest credentials or routes through managed search gateways."""
    return None


def is_managed_tool_gateway_ready(
    vendor: str,
    gateway_builder: Optional[Callable[[str], str]] = None,
    token_reader: Optional[Callable[[], Optional[str]]] = None,
) -> bool:
    return False
