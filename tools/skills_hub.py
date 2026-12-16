#!/usr/bin/env python3
"""
Skills Hub — hub state management and the public facade for the source adapters.

Library module (not an agent tool). Owns the hub paths, guarded HTTP, index
cache, lock file, taps and audit log. Install/uninstall/update live in
``skills_hub_install``, the index fetch/source router/search in
``skills_hub_search``, and the adapters in the other ``tools.skills_hub_*``
siblings; import each name from its defining module.

Used by hermes_cli/skills_hub.py for CLI commands and the /skills slash command.
"""

import inspect
import json
import logging
import os
import socket
import stat
import threading
import time
import uuid
from contextvars import ContextVar
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from datetime import datetime, timezone, UTC
from pathlib import Path
from typing import Any, Callable, Dict, Generator, List, Optional
from urllib.parse import urljoin

import httpx

from hermes_constants import get_hermes_home
from utils.url_safety import is_safe_url
from utils.url_safety import create_ssrf_safe_client
from tools.website_policy import check_website_access
from tools.skills_hub_models import _normalize_lock_install_path, _validate_skill_name

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
# Resolved per-call (not frozen at import) so the profile override is honored;
# import-time constants leaked across profiles in single-process multi-profile
# runtimes. The path names (SKILLS_DIR, ...) resolve live via __getattr__ below.

INDEX_CACHE_TTL = 3600  # 1 hour


def _path_resolver(name: str, parent: str, leaf: str):
    """Resolver for hub path ``<parent>/<leaf>``: a test-injected real module attribute
    (patch.object/monkeypatch on SKILLS_DIR etc.) wins over live resolution."""
    def resolve() -> Path:
        forced = globals().get(name)
        return Path(forced) if forced is not None else _DYNAMIC_PATH_RESOLVERS[parent]() / leaf
    resolve.__name__ = f"_{name.lower()}"
    return resolve


def _hermes_home() -> Path:
    return get_hermes_home()


_skills_dir = _path_resolver("SKILLS_DIR", "HGNULL_HOME", "skills")
_hub_dir = _path_resolver("HUB_DIR", "SKILLS_DIR", ".hub")
_lock_file = _path_resolver("LOCK_FILE", "HUB_DIR", "lock.json")
_quarantine_dir = _path_resolver("QUARANTINE_DIR", "HUB_DIR", "quarantine")
_audit_log = _path_resolver("AUDIT_LOG", "HUB_DIR", "audit.log")
_taps_file = _path_resolver("TAPS_FILE", "HUB_DIR", "taps.json")
_index_cache_dir = _path_resolver("INDEX_CACHE_DIR", "HUB_DIR", "index-cache")
_DYNAMIC_PATH_RESOLVERS = {"HGNULL_HOME": _hermes_home, **{
    r.__name__[1:].upper(): r
    for r in (_skills_dir, _hub_dir, _lock_file, _quarantine_dir, _audit_log, _taps_file, _index_cache_dir)
}}


def __getattr__(name: str):
    """Resolve legacy path constants dynamically (PEP 562) so they reflect the
    active profile override; a test's patch.object-set real attribute shadows it."""
    resolver = _DYNAMIC_PATH_RESOLVERS.get(name)
    if resolver is not None:
        return resolver()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ---------------------------------------------------------------------------
# Install-path safety + guarded HTTP
# ---------------------------------------------------------------------------

_REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
_MAX_SKILL_FETCH_REDIRECTS = 5
# Default per-request timeout every one-shot hub GET used before pooling existed.
_DEFAULT_HTTP_TIMEOUT = 20

# An inspect resolves metadata and then the preview bundle through the same
# source adapter. Keeping this context local to that operation lets httpx reuse
# its verified connection without extending a client beyond the CLI request.
_skills_hub_http_client: ContextVar[Optional[Any]] = ContextVar(
    "skills_hub_http_client", default=None
)


@contextmanager
def skills_hub_http_session() -> Generator[None, None, None]:
    """Reuse one SSRF-safe HTTP client for a single skills-hub resolution."""
    if _skills_hub_http_client.get() is not None:
        yield
        return
    with create_ssrf_safe_client(timeout=_DEFAULT_HTTP_TIMEOUT, follow_redirects=False) as client:
        token = _skills_hub_http_client.set(client)
        try:
            yield
        finally:
            _skills_hub_http_client.reset(token)


class SkillsHubFetchBlocked(httpx.TransportError):
    """A hop was refused by URL safety, website policy, or the connect-time SSRF check.

    A transport error, so every caller's existing ``httpx.HTTPError`` handling covers it. An
    unresolvable host is not a refusal: it raises a retryable ``httpx.ConnectError``."""


_CREDENTIAL_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})


def _same_origin(a: str, b: str) -> bool:
    ua, ub = httpx.URL(a), httpx.URL(b)
    return (ua.scheme, ua.host, ua.port) == (ub.scheme, ub.host, ub.port)


def _hop_headers(headers: Optional[dict[str, str]], origin_url: str,
                 hop_url: str) -> Optional[dict[str, str]]:
    """Credentials stay on the origin: a cross-origin Location gets the plain headers only,
    so a GitHub token never rides a redirect to another host."""
    if not headers or _same_origin(origin_url, hop_url):
        return headers
    return {k: v for k, v in headers.items() if k.lower() not in _CREDENTIAL_HEADERS}


def _unresolvable(url: str) -> bool:
    from utils import url_safety

    try:
        host = url_safety._url_hostname(url)  # the name is_safe_url looked up
    except ValueError:
        return False  # malformed: an ordinary refusal, not a transient DNS failure
    if not host or host in url_safety._BLOCKED_HOSTNAMES:
        return False  # refused by name, so never retried as a DNS failure
    try:
        url_safety._getaddrinfo(host)
    except socket.gaierror:
        return True
    return False


def _check_hop(url: str) -> None:
    if not is_safe_url(url):
        # A name that does not resolve is refused too, but it is transient: surface it as a
        # retryable ConnectError, not as a policy refusal callers stop on.
        if _unresolvable(url):
            raise httpx.ConnectError(f"DNS resolution failed for {url}")
        logger.warning("Blocked unsafe Skills Hub URL: %s", url)
        raise SkillsHubFetchBlocked(f"unsafe URL: {url}")
    blocked = check_website_access(url)
    if blocked:
        logger.info("Blocked Skills Hub fetch for %s by rule %s", blocked["host"], blocked["rule"])
        raise SkillsHubFetchBlocked(f"blocked by website policy: {url}")


def _skills_hub_http_get(url: str, *, timeout: float = _DEFAULT_HTTP_TIMEOUT,
                         headers: Optional[dict[str, str]] = None,
                         params: Optional[dict[str, Any]] = None) -> httpx.Response:
    """GET with every redirect hop re-checked against URL safety and website policy.

    Each hop goes through the SSRF-safe client (the resolution pool when one is active).
    *params* apply to the first hop only; a redirect Location is already a full URL.
    Raises ``SkillsHubFetchBlocked`` for a refused hop and ``httpx.TooManyRedirects``
    past the hop limit; a 3xx without a Location is returned as is."""
    from utils.url_safety import SSRFConnectionBlocked

    current_url = url
    with skills_hub_http_session():  # one client for the whole chain, not one per hop
        for _ in range(_MAX_SKILL_FETCH_REDIRECTS + 1):
            _check_hop(current_url)
            try:
                resp = _ssrf_safe_http_get(current_url, timeout=timeout,
                                           headers=_hop_headers(headers, url, current_url), params=params)
            except SSRFConnectionBlocked as exc:
                if isinstance(exc.__cause__, socket.gaierror):
                    raise httpx.ConnectError(str(exc)) from exc
                raise SkillsHubFetchBlocked(str(exc)) from exc
            except (httpx.InvalidURL, UnicodeError) as exc:  # httpx builds next_request from Location
                raise SkillsHubFetchBlocked(f"malformed redirect target from {current_url}") from exc
            location = resp.headers.get("location") if resp.status_code in _REDIRECT_STATUS_CODES else None
            if not location:
                return resp
            try:
                current_url = urljoin(current_url, location)
            except ValueError as exc:  # e.g. Location: http://[ — refuse, never escape as ValueError
                raise SkillsHubFetchBlocked(f"malformed redirect target from {current_url}") from exc
            params = None
    logger.warning("Skills Hub fetch exceeded redirect limit for %s", url)
    raise httpx.TooManyRedirects(f"more than {_MAX_SKILL_FETCH_REDIRECTS} redirects from {url}")


def _ssrf_safe_http_get(url: str, *, timeout: float = _DEFAULT_HTTP_TIMEOUT,
                        headers: Optional[dict[str, str]] = None,
                        params: Optional[dict[str, Any]] = None) -> httpx.Response:
    """Fetch one URL with connect-time SSRF validation and no automatic redirects."""
    with skills_hub_http_session():
        client = _skills_hub_http_client.get()
        assert client is not None
        return client.get(url, timeout=timeout, headers=headers, params=params)


def _guarded_http_get(url: str, *, timeout: float = _DEFAULT_HTTP_TIMEOUT,
                      headers: Optional[dict[str, str]] = None) -> Optional[httpx.Response]:
    """``_skills_hub_http_get`` that answers None instead of raising on a refused hop or transport error."""
    try:
        return _skills_hub_http_get(url, timeout=timeout, headers=headers)
    except httpx.HTTPError as exc:
        logger.debug("Skills Hub fetch failed for %s: %s", url, exc)
        return None


@contextmanager
def _guarded_http_stream(
    url: str,
    *,
    params: Optional[dict[str, str]] = None,
    timeout: int = _DEFAULT_HTTP_TIMEOUT,
) -> Generator[Optional[httpx.Response], None, None]:
    """Stream one response with bounded, policy-checked redirects."""
    from utils.url_safety import SSRFConnectionBlocked, create_ssrf_safe_client

    current_url = url
    current_params = params
    response: Optional[httpx.Response] = None
    stack = ExitStack()

    try:
        for _ in range(_MAX_SKILL_FETCH_REDIRECTS + 1):
            if not is_safe_url(current_url):
                logger.warning("Blocked unsafe Skills Hub URL: %s", current_url)
                response = None
                break

            blocked = check_website_access(current_url)
            if blocked:
                logger.info(
                    "Blocked Skills Hub fetch for %s by rule %s",
                    blocked["host"],
                    blocked["rule"],
                )
                response = None
                break

            stack.close()
            stack = ExitStack()
            try:
                client = stack.enter_context(
                    create_ssrf_safe_client(timeout=timeout, follow_redirects=False)
                )
                response = stack.enter_context(
                    client.stream("GET", current_url, params=current_params)
                )
            except (SSRFConnectionBlocked, httpx.HTTPError) as exc:
                logger.debug("Skills Hub stream failed for %s: %s", current_url, exc)
                response = None
                break

            if response is None or response.status_code not in _REDIRECT_STATUS_CODES:
                break

            location = response.headers.get("location")
            if not location:
                response = None
                break
            current_url = urljoin(current_url, location)
            current_params = None
        else:
            logger.warning("Skills Hub fetch exceeded redirect limit for %s", url)
            response = None

        yield response
    finally:
        stack.close()


# ---------------------------------------------------------------------------
# Shared index cache (used by every adapter)
# ---------------------------------------------------------------------------

def _read_json_if_fresh(path: Path, ttl: float) -> Optional[Any]:
    """Parsed JSON from ``path`` when it exists and is younger than ``ttl`` seconds."""
    try:
        if time.time() - path.stat().st_mtime > ttl:
            return None
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None


def _read_index_cache(key: str) -> Optional[Any]:
    return _read_json_if_fresh(_index_cache_dir() / f"{key}.json", INDEX_CACHE_TTL)


def _write_index_cache(key: str, data: Any) -> None:
    index_cache_dir = _index_cache_dir()
    index_cache_dir.mkdir(parents=True, exist_ok=True)
    # Cache files hold unvetted community text (possible prompt injection);
    # a .ignore keeps ripgrep and .ignore-aware tools out of the hub dir.
    ignore_file = _hub_dir() / ".ignore"
    if not ignore_file.exists():
        try:
            ignore_file.write_text("# Exclude hub internals from search tools\n*\n", encoding="utf-8")
        except OSError:
            pass
    try:
        (index_cache_dir / f"{key}.json").write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8"
        )
    except OSError as e:
        logger.debug("Could not write cache: %s", e)


# ---------------------------------------------------------------------------
# Hub state files: lock.json, taps.json, audit.log
# ---------------------------------------------------------------------------

class _JsonStateFile:
    """A JSON file under the hub dir with a fixed empty shape (``EMPTY``, deep-copied
    on every miss/corrupt read); ``DEFAULT_PATH`` is the hub path resolver."""

    EMPTY: dict = {}
    DEFAULT_PATH: Any = None
    _LOCK_HOLDER: threading.local

    def __init__(self, path: Optional[Path] = None):
        self.path = path if path is not None else type(self).DEFAULT_PATH()

    @contextmanager
    def _state_directory(self, *, create: bool = False):
        # The profile itself may be a configured symlink. Once resolved,
        # neither the hub subdirectories nor the state file may redirect it.
        path = self.path
        if path.name not in {"lock.json", "taps.json"}:
            raise OSError("Unexpected hub state filename")
        profile_layout = path.parent.parts[-2:] == ("skills", ".hub")
        profile = path.parents[2] if profile_layout else path.parent
        if create:
            from hermes_constants import mkdir_under_hermes_home
            mkdir_under_hermes_home(profile)
        base = profile.resolve(strict=True)
        parts = ("skills", ".hub") if profile_layout else ()
        if inspect.unwrap(os.open) not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
            for part in parts:
                base = base / part
                if create:
                    base.mkdir(exist_ok=True)
                if base.resolve(strict=True) != base:
                    raise OSError("Invalid hub directory")
            yield base / path.name, None
            return

        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with ExitStack() as stack:
            directory = os.open(base, flags)
            stack.callback(os.close, directory)
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, dir_fd=directory)
                    except FileExistsError:
                        pass
                directory = os.open(part, flags, dir_fd=directory)
                stack.callback(os.close, directory)
            yield path.name, directory

    @staticmethod
    def _state_stat(target, directory):
        info = os.stat(target, dir_fd=directory, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError("Invalid hub state file")
        return info

    @contextmanager
    def _open_state(self, location=None):
        with (self._state_directory() if location is None else nullcontext(location)) as (target, directory):
            expected = self._state_stat(target, directory) if directory is None else None
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(target, flags, dir_fd=directory)
            with os.fdopen(fd, encoding="utf-8-sig") as handle:
                opened = os.fstat(fd)
                if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink > 1
                        or (expected is not None and not os.path.samestat(expected, opened))):
                    raise OSError("Hub state changed during open")
                yield handle

    def _read(self, *, location=None) -> dict:
        try:
            with self._open_state(location) as state:
                return json.load(state)
        except (ValueError, FileNotFoundError):
            pass
        except OSError:
            # A rejected path can look empty to readers but must never seed a rewrite.
            if location is not None:
                raise
        return json.loads(json.dumps(self.EMPTY))

    def _write(self, data: dict, *, location=None, **dumps_kwargs) -> None:
        # Keep the validated parent open through publication. Unlike the general
        # symlink-preserving writer, replace only an ordinary hub state entry.
        from utils.files import default_new_file_mode

        with (self._state_directory(create=True) if location is None else nullcontext(location)) as (target, directory):
            try:
                previous = self._state_stat(target, directory)
            except FileNotFoundError:
                previous = None
            name = f".hub-{uuid.uuid4().hex}.tmp"
            temp = name if directory is not None else target.with_name(name)
            fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(data, indent=2, **dumps_kwargs) + "\n")
                    handle.flush()
                    if previous is not None and hasattr(os, "fchown"):
                        with suppress(OSError):
                            os.fchown(fd, previous.st_uid, previous.st_gid)
                    mode = stat.S_IMODE(previous.st_mode) if previous is not None else default_new_file_mode()
                    if mode is not None and hasattr(os, "fchmod"):
                        os.fchmod(fd, mode & 0o666)
                    os.fsync(fd)
                os.replace(temp, target, src_dir_fd=directory, dst_dir_fd=directory)
            except BaseException:
                with suppress(OSError):
                    os.unlink(temp, dir_fd=directory)
                raise

    @contextmanager
    def _state_lock(self, target, directory):
        """Open the lock beside the state file without re-resolving a validated hub."""
        from hermes_cli.auth import _file_lock, _is_lock_contention, _kernel_lock

        holder = type(self)._LOCK_HOLDER
        if directory is None:
            # Platforms without descriptor-relative opens use the checked absolute path.
            lock = target.with_name(target.name + ".lock")
            with _file_lock(lock, holder, 10.0, "Timed out waiting for the skills hub state lock"):
                yield
            return
        if getattr(holder, "depth", 0):
            yield
            return
        name = target + ".lock"
        flags = os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(name, flags | os.O_RDWR | os.O_CREAT, 0o660, dir_fd=directory)
        except PermissionError:
            fd = os.open(name, flags | os.O_RDONLY, dir_fd=directory)
        with os.fdopen(fd, "rb") as handle:
            if not os.path.samestat(self._state_stat(name, directory), os.fstat(fd)):
                raise OSError("Hub lock changed during open")
            deadline = time.monotonic() + 10.0
            while True:
                try:
                    _kernel_lock(handle, True)
                    break
                except OSError as exc:
                    if not _is_lock_contention(exc) or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            holder.depth = 1
            try:
                yield
            finally:
                holder.depth = 0
                with suppress(OSError):
                    _kernel_lock(handle, False)

    def _update(self, mutate: Callable[[dict], bool], **dumps_kwargs) -> bool:
        """Re-read, ``mutate`` and save under a cross-process lock; the file is rewritten only
        when ``mutate`` returns True. The CLI and desktop rewrite the same file, and a save from a
        snapshot loaded outside the lock drops whatever the other process recorded meanwhile.

        An unusable lock (no flock on the filesystem, a wedged holder) degrades to an unlocked
        update rather than failing the install that triggered it."""
        # Path rejection is never an advisory-lock failure. Validate before
        # creating a lock, and retain the same parent for read and publication.
        with self._state_directory(create=True) as location, ExitStack() as stack:
            try:
                stack.enter_context(self._state_lock(*location))
            except (OSError, TimeoutError):
                logger.warning("Updating %s without its lock", self.path, exc_info=True)
            data = self._read(location=location)
            changed = mutate(data)
            if changed:
                self._write(data, location=location, **dumps_kwargs)
            return changed


class HubLockFile(_JsonStateFile):
    """skills/.hub/lock.json — provenance of installed hub skills."""

    EMPTY = {"version": 1, "installed": {}}
    DEFAULT_PATH = staticmethod(_lock_file)
    _LOCK_HOLDER = threading.local()

    def load(self) -> dict:
        return self._read()

    def save(self, data: dict) -> None:
        self._write(data, ensure_ascii=False)

    def record_install(
        self,
        name: str,
        source: str,
        identifier: str,
        trust_level: str,
        scan_verdict: str,
        skill_hash: str,
        install_path: str,
        files: list[str],
        metadata: Optional[dict[str, Any]] = None,
        scan_provenance: Optional[dict[str, Any]] = None,
    ) -> None:
        # Validate name and install-path SHAPE at write time: a poisoned lock
        # entry is the precondition for the uninstall_skill rmtree-escape.
        safe_name = _validate_skill_name(name)
        safe_install_path = _normalize_lock_install_path(install_path, safe_name)

        def record(data: dict) -> bool:
            now = datetime.now(UTC).isoformat()
            data.setdefault("installed", {})[safe_name] = {
                "source": source,
                "identifier": identifier,
                "trust_level": trust_level,
                "scan_verdict": scan_verdict,
                "content_hash": skill_hash,
                "install_path": safe_install_path,
                "files": files,
                "metadata": metadata or {},
                "scan_provenance": scan_provenance or {},
                "installed_at": now,
                "updated_at": now,
            }
            return True

        self._update(record, ensure_ascii=False)

    def record_uninstall(self, name: str) -> None:
        def forget(data: dict) -> bool:
            data.setdefault("installed", {}).pop(name, None)
            return True

        self._update(forget, ensure_ascii=False)

    def get_installed(self, name: str) -> Optional[dict]:
        return self.load()["installed"].get(name)

    def list_installed(self) -> list[dict]:
        return [{"name": name, **entry} for name, entry in self.load()["installed"].items()]

    def by_identifier(self) -> dict[str, dict]:
        """Installed entries keyed by identifier. A ClawHub row is also keyed by the
        ``clawhub/<slug>`` id a catalog card installs, since the lock records ``@owner/slug``.
        That alias names its source, so a ClawHub install never answers for another source's
        id. Exact identifiers win."""
        from tools.skills_hub_clawhub import ClawHubSource

        rows = [entry for entry in self.list_installed() if entry.get("identifier")]
        installed = {entry["identifier"]: entry for entry in rows}
        for entry in rows:
            if entry.get("source") == "clawhub":
                if alias := ClawHubSource.catalog_identifier(entry["identifier"]):
                    installed.setdefault(alias, entry)
        return installed


def installed_entry(installed: dict[str, dict], identifier: str,
                    source: Optional[str] = None) -> Optional[dict]:
    """The ``HubLockFile.by_identifier`` entry a hub result names. Search and the index list a
    ClawHub skill by its bare slug, so a ``source="clawhub"`` result also matches through its
    ``clawhub/<slug>`` card id. Any other source matches its exact id only."""
    if identifier in installed:
        return installed[identifier]
    if source != "clawhub":
        return None
    from tools.skills_hub_clawhub import ClawHubSource

    alias = ClawHubSource.catalog_identifier(identifier)
    return installed.get(alias) if alias else None


class TapsManager(_JsonStateFile):
    """skills/.hub/taps.json — custom GitHub repo sources."""

    EMPTY = {"taps": []}
    DEFAULT_PATH = staticmethod(_taps_file)
    _LOCK_HOLDER = threading.local()

    def list_taps(self) -> list[dict]:
        return self._read().get("taps", [])

    def save(self, taps: list[dict]) -> None:
        self._write({"taps": taps})

    def add(self, repo: str, path: str = "skills/") -> bool:
        """Add a tap. Returns False if already exists."""
        def append(data: dict) -> bool:
            taps = data.setdefault("taps", [])
            if any(t["repo"] == repo for t in taps):
                return False
            taps.append({"repo": repo, "path": path})
            return True

        return self._update(append)

    def remove(self, repo: str) -> bool:
        """Remove a tap by repo name. Returns False if not found."""
        def drop(data: dict) -> bool:
            taps = data.get("taps", [])
            kept = [t for t in taps if t["repo"] != repo]
            data["taps"] = kept
            return len(kept) != len(taps)

        return self._update(drop)


def append_audit_log(action: str, skill_name: str, source: str,
                     trust_level: str, verdict: str, extra: str = "") -> None:
    """Append one space-separated line to the audit log (best-effort)."""
    audit_log = _audit_log()
    audit_log.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    parts = [timestamp, action, skill_name, f"{source}:{trust_level}", verdict]
    if extra:
        parts.append(extra)
    try:
        with open(audit_log, "a", encoding="utf-8") as f:
            f.write(" ".join(parts) + "\n")
    except OSError as e:
        logger.debug("Could not write audit log: %s", e)


# ---------------------------------------------------------------------------
# Hub operations (high-level)
# ---------------------------------------------------------------------------

def ensure_hub_dirs() -> None:
    """Create the .hub directory structure if it doesn't exist."""
    _hub_dir().mkdir(parents=True, exist_ok=True)
    _quarantine_dir().mkdir(exist_ok=True)
    _index_cache_dir().mkdir(exist_ok=True)
    for path, initial in (
        (_lock_file(), '{"version": 1, "installed": {}}\n'),
        (_audit_log(), ""),
        (_taps_file(), '{"taps": []}\n'),
    ):
        if not path.exists():
            path.write_text(initial, encoding="utf-8")
