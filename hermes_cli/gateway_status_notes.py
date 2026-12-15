"""Notes `hgnull gateway status` prints beside the running/not-running verdict."""
from __future__ import annotations

import sys

from utils.safe_diagnostics import safe_detail
from hermes_cli.config import get_hermes_home


def _incompatible_owner_verdict() -> str | None:
    """``incompatible: <reason>`` when the gateway answering for this home is one this hgnull's clients
    (TUI, Desktop, chat) refuse, e.g. an older hgnull's daemon left running across an upgrade."""
    from hermes_cli.gateway_runtime import discover_gateway_endpoint
    try:
        observed = discover_gateway_endpoint(get_hermes_home(), timeout=1.5)
    except (OSError, ValueError):  # discovery reports peers as verdicts; only a bad home lands here
        return None
    if observed.state != "incompatible":
        return None
    return f"incompatible: {observed.reason_code or 'unknown'}"


def report_incompatible_owner(pids) -> bool:
    """Print ✗ (with the fix) when the running gateway cannot serve this hgnull; True if printed.
    ``pids`` names the scanned processes for the manual-run line; empty for a service-managed one."""
    stale = _incompatible_owner_verdict()
    if not stale:
        return False
    running = f"Gateway is running (PID: {', '.join(map(str, pids))})" if pids else "The running gateway"
    print(f"✗ {running} but cannot serve this hgnull ({stale})")
    print("  It was started by another hgnull version; TUI, Desktop and chat cannot attach to it.")
    print("  Replace it with this version:")
    print("    hgnull gateway restart")
    return True


def print_standalone_by_config() -> None:
    """Default-profile status: name the profiles that opted out of the host multiplexer by config,
    so the served set the host gateway reports is not mistaken for the installed roster."""
    from hermes_cli.profiles import get_active_profile_name, profiles_to_serve
    if (get_active_profile_name() or "default") != "default":
        return
    roster = {name for name, _home in profiles_to_serve(True, include_standalone=True)}
    served = {name for name, _home in profiles_to_serve(True)}
    names = sorted(roster - served - {"default"})
    if names:
        print(f"standalone by config (temporary compatibility shim): {', '.join(names)}")


def print_scrubbed_output(result) -> None:
    """Print a captured status command's stdout/stderr through the support-text redactor.
    ``systemctl status`` renders the unit's CGroup tree with every child's full argv, so an MCP
    server launched with ``--api-key <value>`` would otherwise leak into shared status output."""
    from hermes_cli.debug_redaction import redact_debug_support_text

    def status_text(value: str) -> str:
        # Keep newlines and cap each line separately, including command arguments.
        return "".join(safe_detail(line.rstrip("\r\n")) + ("\n" if line.endswith("\n") else "")
                       for line in redact_debug_support_text(value).splitlines(keepends=True))

    if result.stdout:
        print(status_text(result.stdout), end="")
    if result.stderr:
        print(status_text(result.stderr), end="", file=sys.stderr)
