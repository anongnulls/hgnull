"""Isolated provider-home and stdio-MCP environment builders for hgnull.

Every spawned external AI harness and local stdio MCP server receives a strictly
bare allowlisted environment with a synthetic ``HOME`` / ``USERPROFILE`` and
``XDG_*`` tree inside ``<HGNULL_HOME>``. Host dev-toolchain pointers
(``CARGO_HOME``, ``RUSTUP_HOME``, ``GOPATH``, ``GIT_CONFIG_GLOBAL``,
``SSH_AUTH_SOCK``) are never forwarded. Provider-specific authentication
requires explicit opt-in and is never inherited by stdio MCP servers.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys
from collections.abc import Mapping

from agent.isolated_macos_keychain import (
    ISOLATED_MACOS_KEYCHAIN_FILENAME,
    ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME,
    IsolatedMacOsKeychainPaths,
    ensure_isolated_macos_keychain,
    invalidate_isolated_macos_keychain_cache,
    reset_isolated_macos_keychain_cache,
    resolve_isolated_macos_keychain_paths,
)
from hermes_constants import (
    AMBIENT_AUTH_ENV_VAR,
    allow_ambient_auth,
    get_hermes_home,
    get_scratch_dir,
)

_SAFE_SLUG_RE = re.compile(r"[^a-z0-9_-]+")

# Strict bare allowlist of host environment variables forwarded to spawned harnesses and stdio MCPs.
_BASE_ALLOWED_EXACT: frozenset[str] = frozenset({
    "PATH",
    "LANG",
    "TERM",
    "COLORTERM",
    "TZ",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
    "NO_COLOR",
    "FORCE_COLOR",
})

# Windows runtime essentials needed for process launch (case-insensitive key match).
# Excludes host user-profile and temp variables so isolated synthetic paths always win.
_WINDOWS_ALLOWED_UPPER: frozenset[str] = frozenset({
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "WINDIR",
    "SYSTEMDRIVE",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432",
    "PROGRAMDATA",
    "OS",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "NODEFAULTCURRENTDIRECTORYINEXEPATH",
})

_MACOS_USER_KEYS: tuple[str, ...] = ("USER", "LOGNAME")

# Restrict ambient credentials to the selected client. In particular, do
# not silently replace a Claude subscription with API-key billing.
_HARNESS_AUTH_VARS = {
    "claude": ("CLAUDE_CODE_OAUTH_TOKEN",),
    "codex": ("CODEX_API_KEY", "OPENAI_API_KEY"),
}


@dataclass(frozen=True)
class IsolatedHomeLayout:
    """Isolated directory tree under ``<HGNULL_HOME>`` for a provider harness or stdio MCP server."""

    root: Path
    home: Path
    xdg_config: Path
    xdg_data: Path
    xdg_state: Path
    xdg_cache: Path
    tmp: Path


def sanitize_isolation_slug(raw: str | None, *, fallback: str = "default", legacy: bool = False) -> str:
    """Return a filesystem-safe, traversal-free lowercase slug."""
    text = str(raw or "").strip().lower()
    cleaned = _SAFE_SLUG_RE.sub("-", text).strip("-_")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    if len(cleaned) > 64:
        if legacy:
            # Read-only lookup for existing local profiles. The suffix disambiguates
            # old directory names and is not an authentication decision.
            import hashlib
            suffix = hashlib.sha256(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
            return f"{cleaned[:55].rstrip('-_')}-{suffix}"
        from agent.fingerprints import persistent_digest
        digest = persistent_digest(text, purpose="isolation-slug")[:24]
        cleaned = f"{cleaned[:39].rstrip('-_')}-{digest}"
    return cleaned


def _ensure_private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise OSError("Unsafe link in isolated home")
    if sys.platform != "win32":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
    return path


def _resolve_base_home(hermes_home: str | Path | None = None) -> Path:
    if hermes_home is not None:
        return Path(os.path.expanduser(str(hermes_home)))
    return get_hermes_home()


def _resolve_layout(category: str, slug: str, *, hermes_home: str | Path | None = None, create: bool = True) -> IsolatedHomeLayout:
    base = _resolve_base_home(hermes_home)
    category_dir = base / category
    root = category_dir / slug
    home = root / "home"
    xdg = root / "xdg"
    xdg_config = xdg / "config"
    xdg_data = xdg / "data"
    xdg_state = xdg / "state"
    xdg_cache = xdg / "cache"
    tmp = base / "cache" / "scratch"
    if create:
        _ensure_private_dir(category_dir)
        _ensure_private_dir(root)
        _ensure_private_dir(home)
        _ensure_private_dir(xdg)
        _ensure_private_dir(xdg_config)
        _ensure_private_dir(xdg_data)
        _ensure_private_dir(xdg_state)
        _ensure_private_dir(xdg_cache)
        if tmp.parent.is_symlink() or tmp.is_symlink():
            raise OSError("Unsafe link in isolated scratch path")
        try:
            tmp = get_scratch_dir(base, prune=False)
        except OSError:
            tmp = _ensure_private_dir(root / "tmp")
    return IsolatedHomeLayout(
        root=root,
        home=home,
        xdg_config=xdg_config,
        xdg_data=xdg_data,
        xdg_state=xdg_state,
        xdg_cache=xdg_cache,
        tmp=tmp,
    )


def _profile_slug(name: str, fallback: str, parent: Path) -> str:
    current = sanitize_isolation_slug(name, fallback=fallback)
    if len(name or "") > 64 and not (parent / current).exists():
        old = sanitize_isolation_slug(name, fallback=fallback, legacy=True)
        if old != current and (parent / old).is_dir():
            return old
    return current


def resolve_provider_home(
    driver: str,
    *,
    hermes_home: str | Path | None = None,
    create: bool = True,
) -> IsolatedHomeLayout:
    """Resolve (and optionally create 0700) ``<HGNULL_HOME>/providers/<driver>/`` layout."""
    slug = _profile_slug(driver, "provider", _resolve_base_home(hermes_home) / "providers")
    return _resolve_layout("providers", slug, hermes_home=hermes_home, create=create)


def resolve_mcp_home(
    server_id: str,
    *,
    hermes_home: str | Path | None = None,
    create: bool = True,
) -> IsolatedHomeLayout:
    """Resolve (and optionally create 0700) ``<HGNULL_HOME>/mcp/<server-id>/`` layout."""
    slug = _profile_slug(server_id, "default", _resolve_base_home(hermes_home) / "mcp")
    return _resolve_layout("mcp", slug, hermes_home=hermes_home, create=create)


def _build_bare_env(
    layout: IsolatedHomeLayout,
    *,
    base_home: Path,
    preserve_macos_user: bool = False,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    source = os.environ if base_env is None else base_env
    env: dict[str, str] = {}
    for key, value in source.items():
        if key in _BASE_ALLOWED_EXACT or key.startswith("LC_") or key.upper() in _WINDOWS_ALLOWED_UPPER:
            env[key] = value
    if preserve_macos_user and sys.platform == "darwin":
        for key in _MACOS_USER_KEYS:
            if key in source and source[key]:
                env[key] = source[key]
        if not env.get("USER"):
            try:
                import pwd

                pw_name = pwd.getpwuid(os.getuid()).pw_name
                if pw_name:
                    env["USER"] = pw_name
                    env.setdefault("LOGNAME", pw_name)
            except Exception:
                pass
        if not ensure_isolated_macos_keychain(layout.home, create_home_dir=True):
            raise RuntimeError(
                f"Failed to provision isolated macOS keychain inside synthetic home: {layout.home}"
            )

    home_str = str(layout.home)
    tmp_str = str(layout.tmp)
    env["HOME"] = home_str
    env["USERPROFILE"] = home_str
    env["XDG_CONFIG_HOME"] = str(layout.xdg_config)
    env["XDG_DATA_HOME"] = str(layout.xdg_data)
    env["XDG_STATE_HOME"] = str(layout.xdg_state)
    env["XDG_CACHE_HOME"] = str(layout.xdg_cache)
    env["TMPDIR"] = tmp_str
    env["TMP"] = tmp_str
    env["TEMP"] = tmp_str
    env["HGNULL_HOME"] = str(base_home)
    if sys.platform == "win32":
        env["APPDATA"] = str(layout.xdg_config)
        env["LOCALAPPDATA"] = str(layout.xdg_data)
    return env


def build_isolated_harness_env(
    driver: str,
    extra_env: Mapping[str, str] | None = None,
    preserve_macos_user: bool = False,
    *,
    hermes_home: str | Path | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a strictly bare isolated environment for a spawned AI provider harness."""
    base_home = _resolve_base_home(hermes_home)
    layout = resolve_provider_home(driver, hermes_home=base_home, create=True)
    env = _build_bare_env(
        layout,
        base_home=base_home,
        preserve_macos_user=preserve_macos_user,
        base_env=base_env,
    )
    if allow_ambient_auth(base_env):
        from agent.secret_scope import get_secret

        for name in _HARNESS_AUTH_VARS.get(driver, ()):
            value = base_env.get(name) if base_env is not None else get_secret(name)
            if value:
                env[name] = value
                break
    if extra_env:
        for key, value in extra_env.items():
            if value is not None:
                env[str(key)] = str(value)
    if driver == "claude":
        # Claude keys its file-keychain service by the exact config path.
        # Canonicalize only after the raw paths pass directory and keychain
        # validation so a link cannot bypass those checks.
        env["CLAUDE_CONFIG_DIR"] = str(layout.root.resolve(strict=True))
    return env


def build_isolated_mcp_env(
    server_id: str,
    config_env: Mapping[str, str] | None = None,
    *,
    hermes_home: str | Path | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a strictly bare isolated environment for a local stdio MCP server."""
    base_home = _resolve_base_home(hermes_home)
    layout = resolve_mcp_home(server_id, hermes_home=base_home, create=True)
    env = _build_bare_env(
        layout,
        base_home=base_home,
        preserve_macos_user=False,
        base_env=base_env,
    )
    mcp_npx_cache = _ensure_private_dir(base_home / "cache" / "mcp-npx")
    env["npm_config_cache"] = str(mcp_npx_cache)
    if config_env:
        for key, value in config_env.items():
            if value is not None and not getattr(value, "unset_ref", False):
                env[str(key)] = str(value)
    return env


__all__ = [
    "AMBIENT_AUTH_ENV_VAR",
    "ISOLATED_MACOS_KEYCHAIN_FILENAME",
    "ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME",
    "IsolatedHomeLayout",
    "IsolatedMacOsKeychainPaths",
    "allow_ambient_auth",
    "build_isolated_harness_env",
    "build_isolated_mcp_env",
    "ensure_isolated_macos_keychain",
    "invalidate_isolated_macos_keychain_cache",
    "reset_isolated_macos_keychain_cache",
    "resolve_isolated_macos_keychain_paths",
    "resolve_mcp_home",
    "resolve_provider_home",
    "sanitize_isolation_slug",
]
