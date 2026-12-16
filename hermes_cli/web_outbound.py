"""Network policy for dashboard-initiated URL probes and image downloads."""

from __future__ import annotations

import ipaddress
import socket
from typing import Any

import httpx
from fastapi import HTTPException

from utils.url_safety import (
    SSRFConnectionBlocked,
    _SSRFGuardedAsyncNetworkBackend,
    _floor_ipv4_readings,
    _is_always_blocked_ip,
)


def dashboard_url(raw: str) -> httpx.URL:
    """Parse with the same authority rules used on the wire. Never forward embedded credentials."""
    if "\\" in raw or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise HTTPException(400, "Invalid destination")
    try:
        url = httpx.URL(raw)
    except (httpx.InvalidURL, ValueError):
        raise HTTPException(400, "Invalid destination") from None
    if (url.scheme not in ("http", "https") or not url.host or url.userinfo or url.fragment
            or "%" in url.host or url.port == 0):
        raise HTTPException(400, "Invalid destination")
    return url


def _endpoint_identity(value: object) -> str | None:
    """Use the probe's authority and path spelling, including any escaped path segments."""
    if not isinstance(value, str) or not value.strip() or "?" in value or "#" in value:
        return None
    try:
        return str(dashboard_url(value.strip())).rstrip("/")
    except (HTTPException, ValueError):
        return None  # Malformed saved rows confer no access and cannot hide other rows.


def _saved_endpoint(base: str) -> bool:
    """Private addresses require a prior save of this exact endpoint, not just another URL on this host."""
    from hermes_cli.config import read_raw_config
    from hermes_cli.config_providers import ENDPOINT_ADDRESS_FIELDS

    target = _endpoint_identity(base)
    if target is None:
        return False
    cfg = read_raw_config()
    providers = cfg.get("providers")
    entries = [cfg.get("model")]
    if isinstance(cfg.get("custom_providers"), list):
        entries.extend(cfg["custom_providers"])
    if isinstance(providers, dict):
        entries.extend(providers.values())
    return any(
        isinstance(entry, dict) and any(
            _endpoint_identity(entry.get(key)) == target for key in ENDPOINT_ADDRESS_FIELDS
        ) for entry in entries
    )


class UnsavedLocalEndpoint(SSRFConnectionBlocked):
    """The owner can opt into a private model destination by saving it in the current profile."""


class _DashboardBackend(_SSRFGuardedAsyncNetworkBackend):
    """Validate all DNS answers in the connect worker and dial only the checked numeric IPs."""

    def __init__(self, base: str | None):
        super().__init__(None)
        self.base = base

    def _connect_ips(self, host: str, port: int) -> list[str]:
        needs_saved_endpoint = False
        if self.base:
            url = dashboard_url(self.base)
            if (host, port) != (url.raw_host.decode("ascii"), url.port or (443 if url.scheme == "https" else 80)):
                raise SSRFConnectionBlocked("Probe origin changed")
            from agent.model_metadata import is_local_endpoint
            needs_saved_endpoint = is_local_endpoint(self.base)
        ips = []
        for *_, addr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            ip = ipaddress.ip_address(addr[0])
            for candidate in (ip, *_floor_ipv4_readings(ip)):
                if (_is_always_blocked_ip(candidate) or candidate.is_link_local
                        or candidate.is_multicast or candidate.is_unspecified):
                    raise SSRFConnectionBlocked("Destination is not a permitted dashboard endpoint")
                needs_saved_endpoint |= not candidate.is_global
            ips.append(str(ip))
        if not ips:
            raise SSRFConnectionBlocked("No addresses for dashboard endpoint")
        # A DNS name can reach a private address regardless of its spelling. Resolve once
        # and check every answer against the unconditional restrictions before granting access.
        if needs_saved_endpoint:
            if not self.base:
                raise SSRFConnectionBlocked("Private destination is not permitted")
            if not _saved_endpoint(self.base):
                raise UnsavedLocalEndpoint("Local model endpoint has not been saved")
        return list(dict.fromkeys(ips))[:8]


def dashboard_transport(base: str | None = None) -> httpx.AsyncHTTPTransport:
    # Explicit transport bypasses environment proxies, which would perform a second DNS lookup.
    transport = httpx.AsyncHTTPTransport(trust_env=False)
    pool: Any = getattr(transport, "_pool", None)
    if not hasattr(pool, "_network_backend"):
        raise SSRFConnectionBlocked("No connect-time address guard available")
    pool._network_backend = _DashboardBackend(base)
    return transport
