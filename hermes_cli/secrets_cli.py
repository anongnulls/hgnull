"""CLI handlers for ``hgnull secrets bitwarden ...``."""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from hermes_constants import is_launch_only_env_key
from hermes_cli._secrets_common import (
    arg, cfg_str, cli_version, console_safe, disable_secret_source, flag, print_status_panel,
    print_table, prompt_index, register_subcommands, require_enabled, rotate_token, secret_cli_env,
    section_cfg, yn,
)
from hermes_cli.config import get_env_path, load_config, save_config, save_env_value
from hermes_cli.secret_prompt import masked_secret_prompt

# Old names kept bound: tests monkeypatch ``secrets_cli._bws_version``.
_bws_version = cli_version
_yn = yn

_DEFAULT_TOKEN_ENV = "BWS_ACCESS_TOKEN"
_NOT_BSM_TOKEN_WARNING = (
    "[dim]Warning: token doesn't start with '0.' — usually that means "
    "you pasted something other than a BSM access token.[/]"
)
_NOT_BSM_TOKEN_WARNING_CONTINUING = (
    "  [dim]Warning: token doesn't start with '0.' — usually that means "
    "you pasted something other than a BSM access token.  Continuing anyway.[/]"
)


def _load_bw():
    """Import ``agent.secret_sources.bitwarden`` on first use (crypto payload)."""
    from agent.secret_sources import bitwarden as _bw
    return _bw


def __getattr__(name: str):
    """PEP 562 lazy ``bw`` attribute (tests monkeypatch ``secrets_cli.bw``); an eager binding
    would re-import ``cryptography`` at import time.

    Existing callers (and upstream tests) monkeypatch attributes on ``hermes_cli.secrets_cli.bw`` directly.
    Resolving that attribute at module-import time would re-import ``cryptography`` eagerly — the very
    self-lock we are preventing (#86781). Defer the backend import until the first actual attribute access,
    so ``import hermes_cli.secrets_cli`` stays crypto-free while ``secrets_cli.bw.find_bws`` still resolves.
    """
    if name == "bw":
        return _load_bw()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── Argparse wiring — called from hermes_cli.main ──


def register_cli(parent_parser: argparse.ArgumentParser) -> None:
    """Attach the ``bitwarden`` subcommand tree to a parent parser."""
    register_subcommands(parent_parser, "secrets_bw_command", (
        ("setup", "Interactive wizard: install bws, store access token, pick project", cmd_setup, (
            arg("--project-id", "Pre-select a project UUID instead of prompting"),
            arg("--access-token", "Provide the access token non-interactively (will be stored in .env)"),
            arg("--server-url", (
                "Bitwarden region / self-hosted endpoint. Examples: "
                "https://vault.bitwarden.com (US, default), "
                "https://vault.bitwarden.eu (EU), or your self-hosted URL. "
                "Skips the interactive region prompt."
            )),
        )),
        ("status", "Show config + binary + token validation status", cmd_status, ()),
        ("token", "Rotate the access token: validate a new one and store it in .env", cmd_token, (
            arg("--access-token", "Provide the new token non-interactively (default: masked prompt)"),
            flag("--no-verify", "Store without probing Bitwarden first (not recommended)"),
        )),
        ("sync", "Fetch secrets now and report what changed", cmd_sync, (
            flag("--apply", "Actually export the secrets into the current shell's env (default: dry-run)"),
        )),
        ("disable", "Turn off the Bitwarden integration", cmd_disable, ()),
        ("install", "Install the PM-pinned bws binary", cmd_install, (
            flag("--force", "Verify and repair the managed copy"),
        )),
    ))


# ── Handlers ──


def _step(console: Console, n: int, title: str) -> None:
    console.print()
    console.print(f"[bold]Step {n}[/bold]  {title}")


def _setup_binary(bw, console: Console) -> Optional[Path]:
    """Step 1: locate or download bws; None (after printing) on failure."""
    _step(console, 1, "Install the bws CLI")
    try:
        binary = bw.find_bws(install_if_missing=False)
        if binary is None:
            console.print("  No bws on PATH — downloading…")
            binary = bw.install_bws()
        console.print(f"  [bold]✓[/] {binary}  ({_bws_version(binary)})")
        return binary
    except Exception as exc:
        console.print(f"  [bold]✗ Could not install bws: {console_safe(str(exc))}[/]")
        console.print("  Manual install: https://github.com/bitwarden/sdk-sm/releases")
        return None


def _missing_noninteractive_flags(args: argparse.Namespace) -> list[str]:
    """Setup flags a no-TTY run must supply (BWS_SERVER_URL env substitutes for --server-url)."""
    provided = {
        "--access-token": args.access_token,
        "--server-url": (args.server_url or "").strip() or os.environ.get("BWS_SERVER_URL", ""),
        "--project-id": args.project_id}
    return [flag for flag, value in provided.items() if not (value and value.strip())]


def _setup_token(args: argparse.Namespace, console: Console, token_env: str) -> Optional[str]:
    """Step 2: take the token from ``--access-token`` or a masked prompt. Not persisted here:
    ``cmd_setup`` saves it only after the test fetch accepts it, so a bad paste or a Ctrl-C
    mid-wizard never replaces the working token in ``.env``."""
    _step(console, 2, "Provide your access token")
    token = (args.access_token or "").strip() or masked_secret_prompt(f"  Paste access token ({token_env}): ").strip()
    if not token:
        console.print("  [bold]Empty token, aborting.[/]")
        return None
    if not token.startswith("0."):
        console.print(_NOT_BSM_TOKEN_WARNING_CONTINUING)
    return token


def _setup_project(binary: Path, token: str, console: Console, server_url: str) -> Optional[str]:
    """Step 4: list projects and let the user pick one; None (after printing) when none usable."""
    _step(console, 4, "Pick a project")
    projects = _list_projects(binary, token, console, server_url=server_url)
    if projects is None:
        return None
    if not projects:
        console.print("  [dim]No projects visible to this machine account.[/]")
        console.print("  In the Bitwarden web app, open the machine account → Projects tab "
                      "and grant it access to at least one project.")
        return None
    print_table(console, (("#", {"style": "cyan", "width": 4}), "Name", ("ID", {"style": "dim"})),
                ((str(i), console_safe(str(p.get("name", "?"))), console_safe(str(p.get("id", "?"))))
                 for i, p in enumerate(projects, 1)))
    idx = prompt_index(console, f"  Select project [1-{len(projects)}]: ", len(projects))
    return projects[idx - 1]["id"]


def cmd_setup(args: argparse.Namespace) -> int:
    bw = _load_bw()
    console = Console()
    console.print(Panel.fit(
        "[bold]Bitwarden Secrets Manager setup[/bold]\n\n"
        "Need an access token? In the Bitwarden web app:\n"
        "  Secrets Manager → Machine accounts → [your account] →\n"
        "  Access tokens → Create access token\n\n"
        "Copy the token (starts with [bold]0.[/]…) — it cannot be retrieved later.",
        border_style="cyan"))
    if not sys.stdin.isatty():
        missing = _missing_noninteractive_flags(args)
        if missing:
            console.print(
                f"  [bold]Non-interactive mode (no TTY) requires all setup flags.[/]\n"
                f"  Missing: {', '.join(missing)}\n\n"
                "  Usage:\n"
                "    hgnull secrets bitwarden setup \\\n"
                "      --access-token '0.xxx' \\\n"
                "      --server-url 'https://vault.bitwarden.com' \\\n"
                "      --project-id 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx'")
            return 1
    binary = _setup_binary(bw, console)
    if binary is None:
        return 1
    cfg = load_config()
    secrets_cfg = cfg.setdefault("secrets", {}).setdefault("bitwarden", {})
    token_env = secrets_cfg.get("access_token_env", _DEFAULT_TOKEN_ENV)
    token = _setup_token(args, console, token_env)
    if token is None:
        return 1
    _step(console, 3, "Pick a Bitwarden region")
    server_url = _resolve_server_url(args, secrets_cfg, console)
    if server_url is None:
        return 1
    console.print(f"  [bold]✓[/] using {server_url}" if server_url
                  else "  [bold]✓[/] using bws default (US Cloud, https://vault.bitwarden.com)")
    project_id = (args.project_id or "").strip()
    project_given = bool(project_id)
    if not project_given:
        project_id = _setup_project(binary, token, console, server_url)
        if project_id is None:
            return 1
    _step(console, 4 if project_given else 5, "Test fetch")
    try:
        secrets, warnings = bw.fetch_bitwarden_secrets(
            access_token=token, project_id=project_id, binary=binary, use_cache=False, server_url=server_url)
    except Exception as exc:
        console.print(f"  [bold]✗ Fetch failed: {console_safe(str(exc))}[/]")
        return 1
    if not secrets:
        console.print("  [dim]Fetch succeeded but the project has no secrets.[/]")
    else:
        from agent.secret_sources.registry import overrides_existing, preserve_existing_names
        override = bool(secrets_cfg.get("override_existing", True))
        preserve = preserve_existing_names(cfg.get("secrets"))
        print_table(console, (("Name", {"style": "cyan"}), "Status"),
                    ((console_safe(key), _fetch_status(key, token_env, overrides_existing(key, override, preserve)))
                     for key in sorted(secrets)))
    for w in warnings:
        console.print(f"  [dim]warning:[/] {console_safe(w)}")
    save_env_value(token_env, token)
    console.print(f"  [bold]✓[/] access token stored in {get_env_path()} as {token_env}")
    secrets_cfg.update(enabled=True, project_id=project_id, server_url=server_url)
    for key, default in (("access_token_env", token_env), ("cache_ttl_seconds", 300),
                         ("override_existing", True), ("auto_install", True)):
        secrets_cfg.setdefault(key, default)
    save_config(cfg)
    console.print()
    console.print("[bold]✓ Bitwarden Secrets Manager is enabled.[/]  "
                  "Secrets will be pulled at the start of every hgnull process.")
    console.print("  Status:  [bold]hgnull secrets bitwarden status[/]\n"
                  "  Refresh: [bold]hgnull secrets bitwarden sync[/]\n"
                  "  Disable: [bold]hgnull secrets bitwarden disable[/]")
    return 0


def _bw_cfg(cfg: dict) -> dict:
    return section_cfg(cfg, "bitwarden")


def _fetch_status(key: str, token_env: str, override: bool) -> str:
    if key == token_env:
        return "[dim]bootstrap token — never overrides itself[/dim]"
    if os.environ.get(key):
        return ("[dim]already set in env (will be overwritten)[/]" if override
                else "[dim]already set in env (will be kept)[/]")
    return "[bold]new[/]"


def cmd_status(args: argparse.Namespace) -> int:
    bw = _load_bw()
    console = Console()
    bw_cfg = _bw_cfg(load_config())
    enabled = bool(bw_cfg.get("enabled"))
    token_env = bw_cfg.get("access_token_env", _DEFAULT_TOKEN_ENV)
    project_id = bw_cfg.get("project_id", "")
    server_url = cfg_str(bw_cfg, "server_url")
    token = os.environ.get(token_env, "").strip()
    binary = bw.find_bws(install_if_missing=False)
    token_validation, validation_messages = _token_validation_status(
        enabled=enabled, binary=binary, token=token, server_url=server_url)
    print_status_panel(console, "Bitwarden Secrets Manager", (
        ("Enabled", _yn(enabled)),
        ("Token env var", token_env),
        ("Token in env", _yn(bool(token))),
        ("Token validation", token_validation),
        ("Project ID", project_id or "[dim](unset)[/dim]"),
        ("Server URL", server_url or "[dim]default (US Cloud, https://vault.bitwarden.com)[/dim]"),
        ("Override existing", _yn(bool(bw_cfg.get("override_existing", True)))),
        ("Cache TTL (s)", str(bw_cfg.get("cache_ttl_seconds", 300))),
        ("Auto-install", _yn(bool(bw_cfg.get("auto_install", True)))),
        ("bws binary", f"{binary} ({_bws_version(binary)})" if binary else "[dim]not installed[/]"),
    ))
    for message in validation_messages:
        console.print(message)
    if not enabled:
        console.print("\n  Run [bold]hgnull secrets bitwarden setup[/] to enable.")
        return 0
    if not token:
        console.print(f"\n  [dim]Enabled but {token_env} is not set — hgnull will skip BSM "
                      "and warn on next startup.[/]")
    if not project_id:
        console.print("\n  [dim]Enabled but no project_id — nothing to fetch.[/]")
    return 0


def cmd_token(args: argparse.Namespace) -> int:
    """Rotate the BSM access token without re-running the whole setup wizard: probe Bitwarden
    with the new token (unless ``--no-verify``) and only then persist it, so a bad paste never
    bricks the working token."""
    bw = _load_bw()
    console = Console()
    bw_cfg = _bw_cfg(load_config())
    token_env = bw_cfg.get("access_token_env", _DEFAULT_TOKEN_ENV)
    server_url = cfg_str(bw_cfg, "server_url")

    def verify(token: str) -> bool:
        if not token.startswith("0."):
            console.print(_NOT_BSM_TOKEN_WARNING)
        if args.no_verify:
            return True
        binary = bw.find_bws(install_if_missing=True)
        if binary is None:
            console.print("[bold]bws binary not available — cannot verify.  "
                          "Re-run with --no-verify to store anyway.[/]")
            return False
        console.print("Verifying against Bitwarden…")
        projects = _list_projects(binary, token, console, server_url=server_url)
        if projects is None:
            console.print("[bold]✗ Token verification failed (see above) — nothing was changed.[/]")
            return False
        console.print(f"[bold]✓ Token accepted[/] "
                      f"({len(projects)} project{'s' if len(projects) != 1 else ''} visible).")
        project_id = str(bw_cfg.get("project_id", "") or "")
        if project_id and projects and project_id not in {p["id"] for p in projects}:
            console.print(
                f"[dim]Warning: configured project {project_id} is not visible "
                "to this machine account.  Grant it access in the Bitwarden web "
                "app or re-run `hgnull secrets bitwarden setup` to pick a different project.[/]")
        return True

    return rotate_token(
        console, args.access_token, token_env,
        flag="--access-token",
        intro=(
            "Create a new token in the Bitwarden web app:\n"
            "  Secrets Manager → Machine accounts → [your account] → "
            "Access tokens → Create access token\n"
        ),
        prompt=f"Paste new access token ({token_env}): ",
        verify=verify,
        save=save_env_value, env_path=get_env_path, clear_caches=bw.clear_caches,
        disabled_note=None if bw_cfg.get("enabled") else (
            "[dim]Note: the Bitwarden integration is currently disabled — "
            "run `hgnull secrets bitwarden setup` (or set "
            "secrets.bitwarden.enabled: true) to turn it on.[/]"
        ))


def cmd_sync(args: argparse.Namespace) -> int:
    from agent.secret_sources.registry import overrides_existing, preserve_existing_names
    bw = _load_bw()
    console = Console()
    cfg = load_config()
    bw_cfg = _bw_cfg(cfg)
    if not require_enabled(console, bw_cfg, "Bitwarden", "bitwarden"):
        return 1
    token_env = bw_cfg.get("access_token_env", _DEFAULT_TOKEN_ENV)
    token = os.environ.get(token_env, "").strip()
    if not token:
        console.print(f"[bold]{token_env} is not set.[/]")
        return 1
    project_id = bw_cfg.get("project_id", "")
    if not project_id:
        console.print("[bold]No project_id configured.[/]")
        return 1
    try:
        secrets, warnings = bw.fetch_bitwarden_secrets(
            access_token=token, project_id=project_id, use_cache=False, server_url=cfg_str(bw_cfg, "server_url"),
        )
    except Exception as exc:
        console.print(f"[bold]Fetch failed: {console_safe(str(exc))}[/]")
        return 1
    if not secrets:
        console.print("[dim]No secrets in project.[/]")
        return 0
    override = bool(bw_cfg.get("override_existing", True))
    preserve = preserve_existing_names(cfg.get("secrets"))
    rows = []
    applied = 0
    for key in sorted(secrets):
        already = bool(os.environ.get(key))
        if key == token_env:
            action = "[dim]skip (bootstrap token)[/dim]"
        elif is_launch_only_env_key(key):  # #135200: launch environment only
            action = "[dim]skip (launch-only)[/dim]"
        elif already and not overrides_existing(key, override, preserve):
            action = "[dim]skip (already set)[/dim]"
        elif args.apply:
            os.environ[key] = secrets[key]
            applied += 1
            action = "[bold]exported[/]" + (" (overrode)" if already else "")
        else:
            action = "[bold]would export[/]" + (" (overrides)" if already else "")
        rows.append((console_safe(key), action))
    print_table(console, (("Name", {"style": "cyan"}), "Action"), rows, warnings)
    if not args.apply:
        console.print("\n  This was a dry-run — secrets are picked up automatically on the "
                      "next [bold]hermes[/] invocation.  Re-run with [bold]--apply[/] "
                      "to export into the current shell instead.")
    else:
        console.print(f"\n  [bold]Exported {applied} secret(s) into current process.[/]")
    return 0


def cmd_disable(args: argparse.Namespace) -> int:
    return disable_secret_source(
        "bitwarden",
        "[bold]Disabled.[/]  Bitwarden secrets will NOT be pulled on the next "
        "hgnull invocation.\n"
        "  Your access token is left in .env — remove it manually if you also want "
        "to revoke the credential.")


def cmd_install(args: argparse.Namespace) -> int:
    bw = _load_bw()
    console = Console()
    try:
        path = bw.install_bws(force=bool(args.force))
        console.print(f"[bold]✓[/] {path}  ({_bws_version(path)})")
        return 0
    except Exception as exc:
        console.print(f"[bold]Install failed: {console_safe(str(exc))}[/]")
        return 1


# ── Helpers ──


def _token_validation_status(
    *, enabled: bool, binary: Optional[Path], token: str, server_url: str = "",
) -> tuple[str, list[str]]:
    for skipped, reason in ((not enabled, "integration disabled"), (not token, "token missing"),
                            (binary is None, "bws not installed")):
        if skipped:
            return f"[dim]not checked[/dim] ({reason})", []
    messages: list[str] = []
    if not token.startswith("0."):
        messages.append(_NOT_BSM_TOKEN_WARNING_CONTINUING)
    probe_console = Console(file=io.StringIO(), record=True, width=200)
    projects = _list_projects(binary, token, probe_console, server_url=server_url)
    # The probe stays quiet unless something is wrong, so surface whatever it printed either
    # way. A rejected server_url is reported even when the probe then succeeds against the bws
    # default — the endpoint changed under the user, and a silent fallback is exactly what
    # they must not be left with.
    details = probe_console.export_text(styles=False).strip()
    if details:
        # The exported lines are plain text: re-escape so console.print does not
        # re-parse literal markup the probe rendered verbatim.
        messages.extend(console_safe(line.rstrip()) for line in details.splitlines())
    if projects is None:
        return "[bold]failed[/]", messages
    return "[bold]passed[/]", messages


# (substring of the lowercased bws error, follow-up hint) — first match wins.
_PROJECT_LIST_HINTS = (
    (("invalid_client", "400 bad request"),
     "  [dim]'invalid_client' from the US identity endpoint usually "
     "means the token is for a different Bitwarden region.  Re-run "
     "[bold]hgnull secrets bitwarden setup[/] and pick EU or "
     "self-hosted at the region prompt, or set [bold]secrets.bitwarden."
     "server_url[/] in config.yaml.[/]"),
    (("authorization", "invalid"),
     "  [dim]This usually means the access token is wrong or revoked. "
     "Double-check it in the Bitwarden web app.[/]"),
)


def _list_projects(
    binary: Path, token: str, console: Console, *, server_url: str = ""
) -> Optional[list[dict]]:
    """Call ``bws project list`` and return the parsed list, or None on failure."""
    env = secret_cli_env(*_load_bw().BWS_ENV_ALLOW)
    env["BWS_ACCESS_TOKEN"] = token
    if dropped := _load_bw().apply_server_url_to_env(env, server_url):
        console.print(f"  [dim]{dropped}[/]")
    try:
        res = subprocess.run(
            [str(binary), "project", "list", "--output", "json"],
            env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        console.print(f"  [bold]Couldn't list projects: {console_safe(str(exc))}[/]")
        return None
    if res.returncode != 0:
        err = (res.stderr or res.stdout).strip()[:300]
        console.print(f"  [bold]bws project list failed: {console_safe(err)}[/]")
        lowered = err.lower()
        for needles, hint in _PROJECT_LIST_HINTS:
            if any(n in lowered for n in needles):
                console.print(hint)
                break
        return None
    try:
        data = json.loads(res.stdout or "[]")
    except json.JSONDecodeError as exc:
        console.print(f"  [bold]bws returned non-JSON: {console_safe(str(exc))}[/]")
        return None
    if not isinstance(data, list):
        return []
    return [p for p in data if isinstance(p, dict) and p.get("id")]


# Canonical Bitwarden region endpoints; add a new region here and it appears in the prompt.
_REGION_PRESETS = [
    ("US Cloud  (https://vault.bitwarden.com — bws default)", ""),
    ("EU Cloud  (https://vault.bitwarden.eu)", "https://vault.bitwarden.eu"),
]


def _resolve_server_url(
    args: argparse.Namespace, secrets_cfg: dict, console: Console,
) -> Optional[str]:
    """Pick a Bitwarden server URL: ``--server-url``, then ``BWS_SERVER_URL``, then the existing
    ``secrets.bitwarden.server_url``, then the interactive US / EU / self-hosted menu. None (after
    printing) when a custom URL is left empty, or when a non-interactive source supplied a URL that
    fails ``validate_server_url`` — setup must not persist an endpoint the fetch path will refuse
    to use, and the access token is about to be sent there."""
    bw = _load_bw()

    def _checked(candidate: str, origin: str) -> Optional[str]:
        try:
            return bw.validate_server_url(candidate)
        except ValueError as exc:
            console.print(f"  [bold]✗ {origin}: {exc}[/]")
            return None

    if args.server_url and args.server_url.strip():
        return _checked(args.server_url.strip(), "--server-url")
    env_url = os.environ.get("BWS_SERVER_URL", "").strip()
    if env_url:
        console.print(f"  Detected [bold]BWS_SERVER_URL[/]={env_url} in your shell — using it.")
        return _checked(env_url, "BWS_SERVER_URL")
    existing = cfg_str(secrets_cfg, "server_url")
    if existing:
        try:
            bw.validate_server_url(existing)
        except ValueError as exc:
            # A stored bad value must not dead-end setup — that is what the user came to fix.
            console.print(f"  [dim]Ignoring stored server_url: {exc}[/]")
            existing = ""
        else:
            console.print(f"  Existing config: [bold]{existing}[/]. "
                          "Press Enter to keep, or pick a different option below.")
    table = Table(show_header=True, header_style="bold", box=None, padding=(0, 2))
    table.add_column("#", style="cyan", width=4)
    table.add_column("Region / endpoint")
    for i, (label, _url) in enumerate(_REGION_PRESETS, 1):
        table.add_row(str(i), label)
    custom_idx = len(_REGION_PRESETS) + 1
    table.add_row(str(custom_idx), "Self-hosted / custom URL")
    console.print(table)
    prompt = f"  Select region [1-{custom_idx}]" + (" (Enter to keep current)" if existing else "")
    idx = prompt_index(console, prompt + ": ", custom_idx, allow_empty=bool(existing),
                       empty_message="  [bold]Enter a number.[/]")
    if idx == 0:
        return existing
    if idx <= len(_REGION_PRESETS):
        return _REGION_PRESETS[idx - 1][1]
    while True:
        custom = console.input("  Enter your Bitwarden server URL (e.g. https://vault.example.com): ").strip()
        if not custom:
            console.print("  [bold]Empty URL, aborting.[/]")
            return None
        try:
            return bw.validate_server_url(custom)
        except ValueError as exc:  # interactive: let them try again instead of aborting setup
            console.print(f"  [bold]{exc}[/]")
