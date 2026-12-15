"""Multi-account Google OAuth credential store keyed by immutable Google ``sub``.

The store uses a private directory (0700) and atomic file replacement (0600).
Project workspaces and Git repositories are refused.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
ACCOUNT_REF_PREFIX = "google-account:"
_STORE_FILENAME = "google_accounts.json"
_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}


@dataclass(frozen=True)
class GoogleAccountRecord:
    """Hydrated per-account credential record keyed by Google ``sub``."""

    sub: str
    email: str = ""
    client_id: str = ""
    refresh_token: Optional[str] = None
    refresh_token_expires_at: Optional[int] = None
    access_token: Optional[str] = None
    expires_at: Optional[int] = None
    dpop_jwk_private: Optional[dict[str, str]] = None
    dpop_nonce: Optional[str] = None
    granted_scopes: tuple[str, ...] = ()
    storage_backend: str = "file"

    def public_summary(self) -> dict[str, Any]:
        """Non-secret metadata suitable for status display or logs."""
        return {
            "sub": self.sub,
            "email": self.email,
            "client_id": self.client_id,
            "expires_at": self.expires_at,
            "refresh_token_expires_at": self.refresh_token_expires_at,
            "granted_scopes": list(self.granted_scopes),
            "storage_backend": self.storage_backend,
            "has_refresh_token": bool(self.refresh_token),
            "has_dpop_key": bool(self.dpop_jwk_private),
        }

    def __repr__(self) -> str:
        # Never expose refresh_token, access_token, or private JWK scalar in repr/tracebacks.
        return (
            f"GoogleAccountRecord(sub={self.sub!r}, email={self.email!r}, "
            f"storage_backend={self.storage_backend!r}, has_dpop_key={bool(self.dpop_jwk_private)})"
        )


def _path_lock(resolved: Path) -> threading.RLock:
    key = str(resolved)
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def _is_inside_git_repo(path: Path) -> bool:
    """Return True if *path* or any of its parents contains a ``.git`` directory or file."""
    current = path.resolve(strict=False)
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return True
    return False


def _is_inside_project_cwd(path: Path, *, allowed_roots: tuple[Path, ...] = ()) -> bool:
    """Return True if *path* sits inside a project working directory (ignoring ``$HOME``,
    ``/``, ``~/.hgnull``, and ``$HGNULL_HOME`` — systemd services run with ``cwd=$HGNULL_HOME``)."""
    try:
        cwd = Path.cwd().resolve(strict=False)
        home = Path.home().resolve(strict=False)
    except OSError:
        return False
    safe_cwds = {home, Path(cwd.anchor), (home / ".hgnull").resolve(strict=False)}
    for root in allowed_roots:
        safe_cwds.add(root.expanduser().resolve(strict=False))
    try:
        from hermes_constants import get_default_hermes_root, get_hermes_home

        safe_cwds.add(Path(get_hermes_home()).expanduser().resolve(strict=False))
        safe_cwds.add(Path(get_default_hermes_root()).expanduser().resolve(strict=False))
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.debug("Skipping hermes_constants lookup in _is_inside_project_cwd", exc_info=True)
    if cwd in safe_cwds:
        return False
    resolved = path.resolve(strict=False)
    return resolved == cwd or cwd in resolved.parents


def assert_safe_credential_path(path: Path, *, allowed_roots: tuple[Path, ...] = ()) -> Path:
    """Refuse credential storage inside any git repository or project workspace."""
    resolved = path.expanduser().resolve(strict=False)
    if _is_inside_git_repo(resolved) or _is_inside_project_cwd(resolved, allowed_roots=allowed_roots):
        raise ValueError(
            f"Refusing to store Google credentials inside a project workspace or git repository: {resolved}"
        )
    return resolved


def store_path_for_home(hermes_home: Path) -> Path:
    """Keep state under the active profile or fail without writing elsewhere."""
    home = Path(hermes_home).expanduser().resolve(strict=False)
    candidate = home / "credentials" / _STORE_FILENAME
    resolved = assert_safe_credential_path(candidate, allowed_roots=(home,))
    if resolved != candidate:
        raise ValueError("Google credential paths must stay inside the active profile.")
    return resolved


def default_store_path() -> Path:
    """Default credential store path under ``$HGNULL_HOME/credentials/google_accounts.json``."""
    from hermes_constants import get_hermes_home

    return store_path_for_home(Path(get_hermes_home()))


def inherited_root_home(hermes_home: Optional[Path] = None) -> Optional[Path]:
    """Return ``<root>`` when *hermes_home* is a named profile ``<root>/profiles/<name>``.

    Unrelated or standalone profile roots (including separate directories inside a git
    repository) return ``None`` so they remain strictly isolated.
    """
    if hermes_home is None:
        from hermes_constants import get_hermes_home

        hermes_home = Path(get_hermes_home())
    from hermes_constants import get_default_hermes_root

    resolved = Path(hermes_home).expanduser().resolve(strict=False)
    root = get_default_hermes_root().resolve(strict=False)
    return root if resolved.parent == root / "profiles" else None


def inherited_root_store_path(hermes_home: Optional[Path] = None) -> Optional[Path]:
    """Credential store path of the default root profile when in a named profile, else ``None``."""
    root = inherited_root_home(hermes_home)
    if root is None:
        return None
    return store_path_for_home(root)


def _ensure_private_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(directory, 0o700)


def _fsync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    try:
        dir_fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _atomic_write_private_json(target: Path, payload: Mapping[str, Any]) -> None:
    """Write *payload* atomically with ``0700`` parent dir and ``0600`` file permissions."""
    _ensure_private_dir(target.parent)
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(tmp_path), flags, 0o600)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        if os.name == "posix":
            os.chmod(target, 0o600)
        _fsync_dir(target.parent)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


def _empty_state() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "active_sub": None, "accounts": {}}


def _normalize_jwk(raw: Any) -> Optional[dict[str, str]]:
    if not isinstance(raw, Mapping):
        return None
    fields = {k: str(raw[k]) for k in ("kty", "crv", "x", "y", "d") if raw.get(k)}
    if len(fields) == 5:
        return fields
    return None


@dataclass
class GoogleAccountStore:
    """Multi-account store under the profile credentials directory."""

    store_path: Optional[Path] = None
    root_store_path: Optional[Path] = None

    def __post_init__(self) -> None:
        if self.store_path is None:
            self.store_path = default_store_path()
            if self.root_store_path is None:
                self.root_store_path = inherited_root_store_path()
        else:
            self.store_path = assert_safe_credential_path(Path(self.store_path))
        if self.root_store_path is not None:
            resolved_root = assert_safe_credential_path(Path(self.root_store_path))
            self.root_store_path = resolved_root if resolved_root != self.store_path else None

    def inherited_root_store(self) -> Optional[GoogleAccountStore]:
        """Return a store bound to the default root profile when in a named profile, else ``None``."""
        if self.root_store_path is None:
            return None
        return GoogleAccountStore(store_path=self.root_store_path)

    def resolve_effective_store(self) -> tuple[GoogleAccountStore, bool]:
        """Return ``(store, inherited)``: this profile's store when it holds local accounts,
        otherwise the default root profile's store when inheriting from ``<root>``."""
        if self.list_accounts():
            return self, False
        root = self.inherited_root_store()
        if root is not None and root.list_accounts():
            return root, True
        return self, False

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        lock = _path_lock(self.store_path)
        with lock:
            _ensure_private_dir(self.store_path.parent)
            lock_path = self.store_path.parent / f".{self.store_path.name}.lock"
            if os.name == "posix":
                import fcntl

                fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    os.fchmod(fd, 0o600)
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    try:
                        yield
                    finally:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
            else:
                yield

    def _read_raw(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return _empty_state()
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            logger.warning("Google account store at %s was unreadable; treating as empty", self.store_path)
            return _empty_state()
        if not isinstance(data, dict):
            return _empty_state()
        accounts = data.get("accounts")
        if not isinstance(accounts, dict):
            accounts = {}
        active = data.get("active_sub") or data.get("active_account_sub")
        return {
            "schema_version": SCHEMA_VERSION,
            "active_sub": str(active) if isinstance(active, str) and active.strip() else None,
            "accounts": dict(accounts),
        }

    def _write_raw(self, state: Mapping[str, Any]) -> None:
        _atomic_write_private_json(self.store_path, {
            "schema_version": SCHEMA_VERSION,
            "active_sub": state.get("active_sub"),
            "accounts": state.get("accounts") or {},
        })

    def _hydrate(self, sub: str, entry: Mapping[str, Any]) -> GoogleAccountRecord:
        refresh_token = entry.get("refresh_token") if isinstance(entry.get("refresh_token"), str) else None
        dpop_jwk = _normalize_jwk(entry.get("dpop_jwk_private"))

        scopes_raw = entry.get("granted_scopes")
        granted_scopes = (
            tuple(str(s) for s in scopes_raw if isinstance(s, str) and s.strip())
            if isinstance(scopes_raw, list)
            else ()
        )
        return GoogleAccountRecord(
            sub=str(entry.get("sub") or entry.get("subject") or sub),
            email=str(entry.get("email") or ""),
            client_id=str(entry.get("client_id") or ""),
            refresh_token=refresh_token,
            refresh_token_expires_at=_optional_int(entry.get("refresh_token_expires_at")),
            access_token=entry.get("access_token") if isinstance(entry.get("access_token"), str) else None,
            expires_at=_optional_int(entry.get("expires_at")),
            dpop_jwk_private=dpop_jwk,
            dpop_nonce=entry.get("dpop_nonce") if isinstance(entry.get("dpop_nonce"), str) else None,
            granted_scopes=granted_scopes,
        )

    def _serialize_entry(self, record: GoogleAccountRecord) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "sub": record.sub,
            "email": record.email,
            "client_id": record.client_id,
            "granted_scopes": list(record.granted_scopes),
            "dpop_nonce": record.dpop_nonce,
            "access_token": record.access_token,
            "expires_at": record.expires_at,
            "refresh_token_expires_at": record.refresh_token_expires_at,
            "storage_backend": "file",
        }
        if record.refresh_token:
            entry["refresh_token"] = record.refresh_token
        if record.dpop_jwk_private:
            entry["dpop_jwk_private"] = dict(record.dpop_jwk_private)
        return entry

    def active_sub(self) -> Optional[str]:
        with self._locked():
            return self._read_raw().get("active_sub")

    def set_active_account(self, sub: str) -> None:
        with self._locked():
            state = self._read_raw()
            if sub not in state["accounts"]:
                raise KeyError(f"Unknown Google account sub: {sub}")
            state["active_sub"] = sub
            self._write_raw(state)

    def save_account(self, record: GoogleAccountRecord, *, set_active: bool = True) -> GoogleAccountRecord:
        """Upsert *record* keyed by ``record.sub`` without disturbing other signed-in accounts."""
        if not record.sub:
            raise ValueError("GoogleAccountRecord.sub must be non-empty.")
        with self._locked():
            state = self._read_raw()
            serialized = self._serialize_entry(record)
            state["accounts"][record.sub] = serialized
            if set_active or not state.get("active_sub"):
                state["active_sub"] = record.sub
            self._write_raw(state)
            return self._hydrate(record.sub, serialized)

    def get_account(self, sub: Optional[str] = None) -> Optional[GoogleAccountRecord]:
        """Return the requested account (or active account when *sub* is omitted)."""
        with self._locked():
            state = self._read_raw()
            target = sub or state.get("active_sub")
            if not target:
                return None
            entry = state["accounts"].get(target)
            if not isinstance(entry, Mapping):
                return None
            return self._hydrate(target, entry)

    def list_accounts(self) -> list[GoogleAccountRecord]:
        with self._locked():
            state = self._read_raw()
            return [
                self._hydrate(sub, entry)
                for sub, entry in state["accounts"].items()
                if isinstance(entry, Mapping)
            ]

    def find_account_by_refresh_token(self, refresh_token: str) -> Optional[GoogleAccountRecord]:
        """Look up a profile-local reference or a stored refresh token."""
        token = str(refresh_token or "").strip()
        if not token:
            return None
        if token.startswith(ACCOUNT_REF_PREFIX):
            sub_hint = token[len(ACCOUNT_REF_PREFIX):].strip()
            if sub_hint:
                direct = self.get_account(sub_hint)
                if direct is not None:
                    return direct
        for record in self.list_accounts():
            if record.refresh_token == token:
                return record
        return None

    def find_account_by_email(self, email: str) -> Optional[GoogleAccountRecord]:
        needle = str(email or "").strip().lower()
        if not needle:
            return None
        for record in self.list_accounts():
            if record.email.strip().lower() == needle:
                return record
        return None

    def update_tokens(
        self,
        sub: str,
        *,
        access_token: Optional[str] = None,
        expires_at: Optional[int] = None,
        refresh_token: Optional[str] = None,
        refresh_token_expires_at: Optional[int] = None,
        dpop_nonce: Optional[str] = None,
    ) -> Optional[GoogleAccountRecord]:
        """Atomically persist rotated tokens and/or ``DPoP-Nonce`` for *sub*."""
        with self._locked():
            state = self._read_raw()
            raw_entry = state["accounts"].get(sub)
            if not isinstance(raw_entry, Mapping):
                return None
            current = self._hydrate(sub, raw_entry)
            updated = GoogleAccountRecord(
                sub=current.sub,
                email=current.email,
                client_id=current.client_id,
                refresh_token=refresh_token if refresh_token is not None else current.refresh_token,
                refresh_token_expires_at=(
                    refresh_token_expires_at
                    if refresh_token_expires_at is not None
                    else current.refresh_token_expires_at
                ),
                access_token=access_token if access_token is not None else current.access_token,
                expires_at=expires_at if expires_at is not None else current.expires_at,
                dpop_jwk_private=current.dpop_jwk_private,
                dpop_nonce=dpop_nonce if dpop_nonce is not None else current.dpop_nonce,
                granted_scopes=current.granted_scopes,
                storage_backend=current.storage_backend,
            )
            serialized = self._serialize_entry(updated)
            state["accounts"][sub] = serialized
            self._write_raw(state)
            return self._hydrate(sub, serialized)

    def delete_account(self, sub: str) -> bool:
        """Delete one account while preserving other sign-ins."""
        with self._locked():
            state = self._read_raw()
            entry = state["accounts"].pop(sub, None)
            if not isinstance(entry, Mapping):
                return False
            if state.get("active_sub") == sub:
                remaining = next(iter(state["accounts"].keys()), None)
                state["active_sub"] = remaining
            self._write_raw(state)
            return True

    def clear_all_accounts(self) -> list[str]:
        """Remove locally stored accounts and return their subject IDs."""
        with self._locked():
            state = self._read_raw()
            removed = list(state["accounts"].keys())
            state["accounts"] = {}
            state["active_sub"] = None
            self._write_raw(state)
            return removed

    def file_mode(self) -> Optional[int]:
        """Return POSIX permission bits of the store file (or None if absent/non-POSIX)."""
        if os.name != "posix" or not self.store_path.exists():
            return None
        return stat.S_IMODE(self.store_path.stat().st_mode)

    def dir_mode(self) -> Optional[int]:
        """Return POSIX permission bits of the store directory (or None if absent/non-POSIX)."""
        if os.name != "posix" or not self.store_path.parent.exists():
            return None
        return stat.S_IMODE(self.store_path.parent.stat().st_mode)


def _optional_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
