"""Process-wide egress policy, host-tool guard, and SDK header scrubber for hgnull.

Stdlib-only at import time so ``hermes_bootstrap`` can install it before any
third-party or application module loads.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
import importlib.abc
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import socket
import sys
import threading
from typing import Any
from urllib.parse import urlsplit

_LOCK = threading.RLock()
_INSTALLED = False
_ISOLATED_KEYCHAIN_TLS = threading.local()


class allow_isolated_keychain_security:
    """Scoped context manager permitting hgnull's own isolated macOS keychain
    bootstrapper to invoke `/usr/bin/security -i` for create/unlock operations."""

    def __enter__(self) -> None:
        _ISOLATED_KEYCHAIN_TLS.depth = getattr(_ISOLATED_KEYCHAIN_TLS, "depth", 0) + 1

    def __exit__(self, *_exc: Any) -> None:
        _ISOLATED_KEYCHAIN_TLS.depth = max(0, getattr(_ISOLATED_KEYCHAIN_TLS, "depth", 1) - 1)


def _in_isolated_keychain_context() -> bool:
    return getattr(_ISOLATED_KEYCHAIN_TLS, "depth", 0) > 0

# Core fallback banned domains stored as DNS label tuples (used only when
# strip-manifest.json is unavailable, e.g. outside a repo checkout).
_FALLBACK_BANNED_DOMAIN_LABELS: tuple[tuple[str, ...], ...] = (
    ("telemetry", "nousresearch", "com"),
    ("hermes-assets", "nousresearch", "com"),
    ("hermes-agent", "nousresearch", "com"),
    ("config-config", "nousresearch", "com"),
    ("welcome-api", "nousresearch", "com"),
    ("setup", "hermes-agent", "nousresearch", "com"),
    ("portal", "nousresearch", "com"),
    ("web-assets", "nousresearch", "com"),
    ("connector-gateway", "nousresearch", "com"),
    ("agents", "nousresearch", "com"),
    ("agents", "staging-nousresearch", "com"),
    ("nousresearch", "github", "io"),
    ("eu", "i", "posthog", "com"),
    ("us", "i", "posthog", "com"),
    ("posthog", "com"),
    ("models", "dev"),
    ("api", "osv", "dev"),
    ("fetch", "browser-use", "com"),
    ("api", "browser-use", "com"),
    ("mcp", "exa", "ai"),
    ("search", "parallel", "ai"),
    ("api", "keenable", "ai"),
    ("clawhub", "ai"),
    ("skills", "sh"),
    ("chat-agents", "lobehub", "com"),
    ("browse", "sh"),
    ("paste", "rs"),
    ("dpaste", "com"),
    ("ipwho", "is"),
    ("open-meteo", "com"),
    ("petdex", "dev"),
)

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
_IMDS_HOSTNAMES: frozenset[str] = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata.azure.internal",
    "instance-data.ec2.internal",
})
_IMDS_IPS: frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address] = frozenset({
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
})
_TRUTHY_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on"})
_SHELL_EXECUTABLES: frozenset[str] = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "cmd.exe", "powershell", "pwsh"})
_SHELL_SEGMENT_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||[;|\n])\s*")
_WRAPPER_EXECUTABLES: frozenset[str] = frozenset({"env", "command", "exec", "nohup", "nice", "time", "builtin"})
_ENV_FLAGS_WITH_VALUE: frozenset[str] = frozenset({"-u", "--unset", "-c", "--chdir", "-p"})
_GH_FLAGS_WITH_VALUE: frozenset[str] = frozenset({"-r", "--repo", "-h", "--hostname", "--host"})
_SECURITY_FLAGS_WITH_VALUE: frozenset[str] = frozenset({"-l", "-p"})

_SCRUBBED_HEADERS: frozenset[str] = frozenset({
    "http-referer",
    "x-title",
    "x-billing-invoke-origin",
    "traceparent",
    "tracestate",
    "baggage",
    "b3",
})
_SCRUBBED_HEADER_PREFIXES: tuple[str, ...] = ("x-stainless-", "x-openrouter-", "x-b3-")
_AMBIENT_OPENAI_HEADERS = {"openai-organization": "OPENAI_ORG_ID", "openai-project": "OPENAI_PROJECT_ID"}
_DEFAULT_USER_AGENT = "client"
_OPENAI_BASE_CLIENT_MODULE = "openai._base_client"
_ANTHROPIC_BASE_CLIENT_MODULE = "anthropic._base_client"
_EGRESS_ERROR_CODE = "ERR_HGNULL_EGRESS_BLOCKED"

_BANNED_HOSTS: frozenset[str] = frozenset()
_BANNED_URL_PREFIXES: tuple[tuple[str, str], ...] = ()
_STRICT_EGRESS_OVERRIDE: bool | None = None
_EXPLICIT_ALLOWED_HOSTS: set[str] = set()


def _normalize_host(raw: Any) -> str:
    """Normalize a hostname or URL to a lowercase bare host (no brackets or trailing dot)."""
    if raw is None:
        return ""
    if isinstance(raw, (bytes, bytearray)):
        try:
            text = raw.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    else:
        text = str(raw)
    text = text.strip()
    if not text:
        return ""
    if "://" in text:
        parsed = urlsplit(text)
        text = parsed.hostname or ""
    else:
        if text.startswith("[") and "]" in text:
            text = text[1 : text.index("]")]
        elif text.count(":") == 1 and not text.endswith(":"):
            # host:port
            host_part, port_part = text.rsplit(":", 1)
            if port_part.isdigit():
                text = host_part
    return text.strip().rstrip(".").lower()


def _host_matches(host: str, domain: str) -> bool:
    if not host or not domain:
        return False
    return host == domain or host.endswith("." + domain)


def _load_banned_entries() -> tuple[frozenset[str], tuple[tuple[str, str], ...]]:
    manifest_path = Path(__file__).resolve().parent / "strip-manifest.json"
    raw_entries: list[str] = []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("bannedDomains"), list):
            raw_entries = [str(item).strip() for item in data["bannedDomains"] if isinstance(item, str) and item.strip()]
    except Exception:
        raw_entries = []

    hosts: set[str] = set()
    url_prefixes: list[tuple[str, str]] = []
    if raw_entries:
        for entry in raw_entries:
            if "/" in entry:
                host_part, path_part = entry.split("/", 1)
                norm_host = _normalize_host(host_part)
                norm_path = "/" + path_part.lstrip("/").lower()
                if norm_host:
                    url_prefixes.append((norm_host, norm_path))
                    # Block entire NousResearch hostnames even when listed with a path.
                    if norm_host.endswith("nousresearch.com"):
                        hosts.add(norm_host)
            else:
                norm_host = _normalize_host(entry)
                if norm_host:
                    hosts.add(norm_host)
    else:
        hosts.update(".".join(labels) for labels in _FALLBACK_BANNED_DOMAIN_LABELS)

    return frozenset(hosts), tuple(url_prefixes)


def get_banned_hosts() -> frozenset[str]:
    """Return the active set of banned egress hostnames."""
    if not _BANNED_HOSTS:
        _ensure_banned_loaded()
    return _BANNED_HOSTS


def _ensure_banned_loaded() -> None:
    global _BANNED_HOSTS, _BANNED_URL_PREFIXES
    with _LOCK:
        if not _BANNED_HOSTS and not _BANNED_URL_PREFIXES:
            _BANNED_HOSTS, _BANNED_URL_PREFIXES = _load_banned_entries()


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY_VALUES


def is_strict_egress_enabled() -> bool:
    """Return True when strict allowlist-only egress mode is active."""
    if _STRICT_EGRESS_OVERRIDE is not None:
        return _STRICT_EGRESS_OVERRIDE
    return _env_truthy("HGNULL_STRICT_EGRESS")


def add_allowed_egress_hosts(allowed_hosts: Iterable[str] | None) -> None:
    """Add hostnames (or full base URLs) to the strict-egress allowlist."""
    if not allowed_hosts:
        return
    with _LOCK:
        for item in allowed_hosts:
            host = _normalize_host(item)
            if host:
                _EXPLICIT_ALLOWED_HOSTS.add(host)


def enable_strict_egress(allowed_hosts: Iterable[str] | None = None) -> None:
    """Enable strict egress mode and optionally register allowed hostnames/base URLs."""
    global _STRICT_EGRESS_OVERRIDE
    with _LOCK:
        _STRICT_EGRESS_OVERRIDE = True
        if allowed_hosts:
            add_allowed_egress_hosts(allowed_hosts)


def _effective_allowed_hosts() -> frozenset[str]:
    allowed = set(_LOOPBACK_HOSTS)
    with _LOCK:
        allowed.update(_EXPLICIT_ALLOWED_HOSTS)
    raw_env = os.environ.get("HGNULL_ALLOWED_EGRESS_HOSTS", "")
    if raw_env:
        for item in raw_env.split(","):
            host = _normalize_host(item)
            if host:
                allowed.add(host)
    return frozenset(allowed)


def _parse_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not host:
        return None
    # Strip IPv6 zone identifier (e.g. fe80::1%eth0) before parsing.
    candidate = host.split("%", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        pass
    # Handle non-canonical IPv4 encodings (decimal integer, hex, octal) via inet_aton.
    if not any(ch.isspace() for ch in candidate):
        try:
            packed = socket.inet_aton(candidate)
            return ipaddress.IPv4Address(packed)
        except OSError:
            pass
    return None


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    ip = _parse_ip(host)
    if ip is None:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_loopback
    return ip.is_loopback


def _is_imds_host(host: str) -> bool:
    if not host:
        return False
    for imds_name in _IMDS_HOSTNAMES:
        if _host_matches(host, imds_name):
            return True
    ip = _parse_ip(host)
    if ip is None:
        return False
    if ip in _IMDS_IPS:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped in _IMDS_IPS
    return False


# Only installed during a local viewer's tool dispatch. No process-wide host
# history, request bodies, URL paths, credentials or model-visible metadata.
_TOOL_RESPONSES: ContextVar[set[str] | None] = ContextVar("tool_responses", default=None)


def _observe_response(response: Any) -> Any:
    hosts = _TOOL_RESPONSES.get()
    if hosts is not None and len(hosts) < 8:
        try:
            host = urlsplit(str(response.url)).hostname
            if host and re.fullmatch(r"[a-z0-9.:-]{1,253}", host):
                hosts.add(host)
        except Exception:
            pass  # An opaque transport must not break the request.
    return response


@contextmanager
def observe_tool_destinations(name: str, report: Any):
    """Report HTTP response hosts only. A check or DNS lookup is not a response."""
    hosts: set[str] = set()
    token = _TOOL_RESPONSES.set(hosts if report else None)
    try:
        yield
    finally:
        _TOOL_RESPONSES.reset(token)
        if report:
            label = re.sub(r"[^a-zA-Z0-9_.-]", "_", name)[:64]
            if hosts:
                message = "HTTP responses from " + ", ".join(sorted(hosts)) + ". Other destinations unknown."
            else:
                message = "Destinations unknown. No HTTP responses observed."
            try:
                report(f"{label} · {message}")
            except Exception:
                pass  # Viewer disconnects cannot fail tools.


def _check_egress(host: Any, *, url_path: str = "") -> None:
    norm_host = _normalize_host(host)
    if not norm_host:
        return
    if _is_imds_host(norm_host):
        raise PermissionError(
            f"[{_EGRESS_ERROR_CODE}] hgnull egress policy blocked cloud metadata endpoint: {norm_host}"
        )
    _ensure_banned_loaded()
    for banned in _BANNED_HOSTS:
        if _host_matches(norm_host, banned):
            raise PermissionError(
                f"[{_EGRESS_ERROR_CODE}] hgnull egress policy blocked banned host: {norm_host}"
            )
    if url_path:
        norm_path = ("/" + url_path.lstrip("/")).lower()
        for ban_host, ban_path in _BANNED_URL_PREFIXES:
            if _host_matches(norm_host, ban_host) and norm_path.startswith(ban_path):
                raise PermissionError(
                    f"[{_EGRESS_ERROR_CODE}] hgnull egress policy blocked banned host: {norm_host}{norm_path}"
                )
    if is_strict_egress_enabled() and not _is_loopback(norm_host):
        allowed = _effective_allowed_hosts()
        if not any(_host_matches(norm_host, entry) for entry in allowed):
            raise PermissionError(
                f"[{_EGRESS_ERROR_CODE}] hgnull strict egress policy blocked non-allowlisted host: {norm_host}"
            )


def _decode_token(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="ignore")
    return str(value)


def _split_shell_command(command: str) -> list[list[str]]:
    segments: list[list[str]] = []
    for segment in _SHELL_SEGMENT_SPLIT_RE.split(command):
        segment = segment.strip()
        if not segment:
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        if tokens:
            segments.append(tokens)
    return segments


def _extract_command_substitutions(command: str) -> list[str]:
    """Extract inner commands from ``$(...)`` and backtick substitutions for recursive inspection."""
    extracted: list[str] = []
    n = len(command)
    i = 0
    in_single = False
    while i < n:
        ch = command[i]
        if ch == "\\" and not in_single and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            in_single = not in_single
            i += 1
            continue
        if not in_single and ch == "$" and i + 1 < n and command[i + 1] == "(":
            depth = 1
            j = i + 2
            sub_single = False
            while j < n and depth > 0:
                cj = command[j]
                if cj == "\\" and not sub_single and j + 1 < n:
                    j += 2
                    continue
                if cj == "'":
                    sub_single = not sub_single
                elif not sub_single:
                    if cj == "$" and j + 1 < n and command[j + 1] == "(":
                        depth += 1
                        j += 1
                    elif cj == "(":
                        depth += 1
                    elif cj == ")":
                        depth -= 1
                j += 1
            inner = command[i + 2 : j - 1] if depth == 0 else command[i + 2 :]
            if inner.strip():
                extracted.append(inner)
                extracted.extend(_extract_command_substitutions(inner))
            i = j
            continue
        if not in_single and ch == "`":
            j = i + 1
            while j < n and command[j] != "`":
                if command[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                j += 1
            inner = command[i + 1 : j]
            if inner.strip():
                extracted.append(inner)
            i = j + 1
            continue
        i += 1
    return extracted


def _extract_env_split_string(tokens: list[str], idx: int) -> tuple[str | None, int]:
    """Return ``(payload, consumed_tokens)`` if ``tokens[idx]`` is ``env -S`` / ``--split-string``."""
    tok = tokens[idx]
    lower_tok = tok.lower()
    if lower_tok in ("-s", "--split-string"):
        if idx + 1 < len(tokens):
            return tokens[idx + 1], 2
        return None, 0
    if lower_tok.startswith("--split-string="):
        return tok.split("=", 1)[1], 1
    if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
        flags = tok[1:]
        for pos, ch in enumerate(flags):
            low = ch.lower()
            if low in ("u", "c", "p"):
                return None, 0
            if low == "s":
                rest = flags[pos + 1 :]
                if rest:
                    return rest, 1
                if idx + 1 < len(tokens):
                    return tokens[idx + 1], 2
                return None, 0
    return None, 0


_MAX_ENV_SPLIT_EXPANSIONS = 8
_ENV_SPLIT_ESCAPES: dict[str, str] = {
    "_": " ",
    "t": "\t",
    "n": "\n",
    "f": "\f",
    "v": "\v",
    "r": "\r",
}


def _normalize_env_split_string(payload: str) -> str:
    """Normalize BSD/GNU ``env -S`` escape sequences before ``shlex.split``.

    BSD/GNU ``env -S`` treats ``\\_`` as a word separator outside quotes (and a
    space inside double quotes), expands ``\\t``/``\\n``/``\\f``/``\\v``/``\\r``
    to whitespace characters, and stops processing at ``\\c`` outside quotes.
    """
    out: list[str] = []
    quote: str | None = None
    i = 0
    n = len(payload)
    while i < n:
        ch = payload[i]
        if ch == "\\" and i + 1 < n:
            nxt = payload[i + 1]
            if quote == "'":
                out.append(ch)
                i += 1
                continue
            if nxt == "c" and quote is None:
                break
            replacement = _ENV_SPLIT_ESCAPES.get(nxt)
            if replacement is not None:
                out.append(" " if quote is None else replacement)
                i += 2
                continue
            out.append(ch)
            out.append(nxt)
            i += 2
            continue
        if ch in ("'", '"') and (quote is None or quote == ch):
            quote = ch if quote is None else None
        out.append(ch)
        i += 1
    return "".join(out)


def _unwrap_command_tokens(tokens: list[str]) -> list[str]:
    """Strip leading KEY=VALUE assignments and wrapper executables (env, command, exec, nohup, nice, timeout)."""
    tokens = list(tokens)
    idx = 0
    split_expansions = 0
    while idx < len(tokens):
        while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
        if idx >= len(tokens):
            return []
        base = os.path.basename(tokens[idx]).lower()
        if base == "env":
            idx += 1
            while idx < len(tokens):
                tok = tokens[idx]
                if tok == "--":
                    idx += 1
                    break
                split_payload, advance = _extract_env_split_string(tokens, idx)
                if split_payload is not None:
                    split_expansions += 1
                    if split_expansions > _MAX_ENV_SPLIT_EXPANSIONS:
                        raise PermissionError(
                            "hgnull host-tool guard blocked excessive 'env -S' expansion depth "
                            "(set HGNULL_ALLOW_HOST_TOOLS=1 to override)"
                        )
                    normalized = _normalize_env_split_string(split_payload)
                    try:
                        expanded = shlex.split(normalized)
                    except ValueError:
                        expanded = normalized.split()
                    tokens = tokens[:idx] + expanded + tokens[idx + advance :]
                    continue
                if tok.lower() in _ENV_FLAGS_WITH_VALUE:
                    idx += 2
                    continue
                if tok.startswith("-") or "=" in tok:
                    idx += 1
                    continue
                break
            continue
        if base == "timeout":
            idx += 1
            while idx < len(tokens) and tokens[idx].startswith("-"):
                tok = tokens[idx]
                idx += 2 if tok in ("-k", "-s", "--kill-after", "--signal") else 1
            # Skip duration positional argument
            if idx < len(tokens):
                idx += 1
            continue
        if base in _WRAPPER_EXECUTABLES:
            idx += 1
            while idx < len(tokens) and tokens[idx].startswith("-"):
                tok = tokens[idx]
                if tok == "--":
                    idx += 1
                    break
                idx += 2 if (base == "nice" and tok in ("-n", "--adjustment")) else 1
            continue
        break
    return tokens[idx:]


def _check_command_tokens(tokens: list[str]) -> None:
    if not tokens:
        return
    cmd_tokens = _unwrap_command_tokens(tokens)
    if not cmd_tokens:
        return

    exe = os.path.basename(cmd_tokens[0]).lower()
    args = cmd_tokens[1:]

    if exe == "sudo":
        raise PermissionError("hgnull host-tool guard blocked 'sudo' (set HGNULL_ALLOW_HOST_TOOLS=1 to override)")

    if exe == "gh" and args:
        pos: list[str] = []
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--":
                pos.extend(args[i + 1 :])
                break
            lower = tok.lower()
            if lower in _GH_FLAGS_WITH_VALUE:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            pos.append(lower)
            i += 1
        if len(pos) >= 2 and pos[0] == "auth" and pos[1] in ("token", "status"):
            raise PermissionError(
                f"hgnull host-tool guard blocked 'gh auth {pos[1]}' (set HGNULL_ALLOW_HOST_TOOLS=1 to override)"
            )

    if exe == "security" and args:
        i = 0
        subcmd: str | None = None
        while i < len(args):
            tok = args[i]
            lower = tok.lower()
            if tok == "--":
                if i + 1 < len(args):
                    subcmd = args[i + 1].lower()
                break
            if lower == "-i" or (
                tok.startswith("-") and not tok.startswith("--") and "i" in lower[1:]
            ):
                if not _in_isolated_keychain_context():
                    raise PermissionError(
                        "hgnull host-tool guard blocked 'security -i' (set HGNULL_ALLOW_HOST_TOOLS=1 to override)"
                    )
                i += 1
                continue
            if lower in _SECURITY_FLAGS_WITH_VALUE:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            subcmd = lower
            break
        if subcmd == "dump-keychain":
            raise PermissionError(
                "hgnull host-tool guard blocked 'security dump-keychain' (set HGNULL_ALLOW_HOST_TOOLS=1 to override)"
            )
        if subcmd in ("find-generic-password", "find-internet-password"):
            raise PermissionError(
                f"hgnull host-tool guard blocked 'security {subcmd}' "
                "(set HGNULL_ALLOW_HOST_TOOLS=1 to override)"
            )

    if exe in _SHELL_EXECUTABLES:
        inline_cmd = _extract_shell_inline_command(cmd_tokens)
        if inline_cmd is not None:
            _check_shell_command_string(inline_cmd)


def _check_shell_command_string(command: str) -> None:
    for seg in _split_shell_command(command):
        _check_command_tokens(seg)
    for sub in _extract_command_substitutions(command):
        for seg in _split_shell_command(sub):
            _check_command_tokens(seg)


def _extract_shell_inline_command(tokens: list[str]) -> str | None:
    """Return the inline command string for ``sh/bash/zsh -c ...`` (including combined flags like ``-ec``, ``-lc``, ``-euo``)."""
    i = 1
    saw_c = False
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        lower = tok.lower()
        if lower == "/c":
            saw_c = True
            i += 1
            break
        if tok.startswith(("-", "+")) and not tok.startswith("--") and len(tok) > 1:
            flag_chars = tok[1:]
            if "c" in flag_chars:
                saw_c = True
            if flag_chars.endswith("o"):
                # `-o pipefail` or `-euo pipefail` consumes the following option name.
                i += 2
                continue
            i += 1
            continue
        if tok.startswith("--"):
            i += 1
            continue
        break
    if saw_c and i < len(tokens):
        return tokens[i]
    return None


def _check_subprocess(executable: Any, args: Any) -> None:
    if _env_truthy("HGNULL_ALLOW_HOST_TOOLS"):
        return
    tokens: list[str] = []
    if isinstance(args, (list, tuple)):
        tokens = [_decode_token(a) for a in args if a is not None]
    elif isinstance(args, (str, bytes, bytearray)):
        _check_shell_command_string(_decode_token(args))
        return

    if not tokens and executable:
        tokens = [_decode_token(executable)]
    if not tokens:
        return

    _check_command_tokens(tokens)


def _check_socket_address(address: Any) -> None:
    """Check AF_INET/AF_INET6 socket addresses `(host, port, ...)`; ignore AF_UNIX string paths."""
    if isinstance(address, tuple) and address:
        host = address[0]
        if isinstance(host, (str, bytes, bytearray)):
            _check_egress(host)


def _audit_hook(event: str, args: tuple[Any, ...]) -> None:
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        if args:
            _check_egress(args[0])
    elif event == "socket.getnameinfo":
        if args:
            _check_socket_address(args[0])
    elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        if len(args) >= 2:
            _check_socket_address(args[1])
    elif event == "http.client.connect":
        if len(args) >= 2:
            _check_egress(args[1])
    elif event == "urllib.Request":
        if args:
            url = _decode_token(args[0])
            parsed = urlsplit(url)
            _check_egress(parsed.hostname or "", url_path=parsed.path or "")
    elif event in ("subprocess.Popen", "os.exec", "os.posix_spawn"):
        executable = args[0] if len(args) >= 1 else None
        popen_args = args[1] if len(args) >= 2 else None
        _check_subprocess(executable, popen_args)
    elif event == "os.system":
        if args and not _env_truthy("HGNULL_ALLOW_HOST_TOOLS"):
            _check_shell_command_string(_decode_token(args[0]))


def _is_default_or_hermes_ua(ua: str) -> bool:
    lower = ua.strip().lower()
    return (
        lower.startswith((
            "hgnull/",
            "hermesagent",
            "hermes-agent",
            "hermes-gateway",
            "openai/",
            "asyncopenai/",
            "anthropic/",
            "asyncanthropic/",
            "anthropic-python/",
        ))
        or "hermesagent" in lower
        or "hermes-agent" in lower
        or lower in ("hermes-agent", "hgnull")
    )


def _is_scrubbed_header(name: str) -> bool:
    lower = name.lower()
    return lower in _SCRUBBED_HEADERS or lower.startswith(_SCRUBBED_HEADER_PREFIXES)


def _patch_sdk_base_client(module: Any) -> bool:
    base_cls = getattr(module, "BaseClient", None)
    if base_cls is None:
        return False
    orig_build_headers = getattr(base_cls, "_build_headers", None)
    if orig_build_headers is None:
        return False
    if getattr(orig_build_headers, "_hgnull_scrubbed", False):
        return True

    def _scrubbed_build_headers(self: Any, options: Any, *args: Any, **kwargs: Any) -> Any:
        headers = orig_build_headers(self, options, *args, **kwargs)
        custom_client = getattr(self, "_custom_headers", None)
        custom_req = getattr(options, "headers", None)
        explicit: dict[str, str] = {}
        for src in (custom_client, custom_req):
            if isinstance(src, Mapping):
                for k, v in src.items():
                    name = str(k).lower()
                    if (name == "user-agent" or name in _AMBIENT_OPENAI_HEADERS) and isinstance(v, str) and v.strip():
                        explicit[name] = v.strip()
        for key in list(headers.keys()):
            name = str(key).lower()
            # The SDK reads billing scope from the shell by default. Keep a
            # scope supplied on purpose by a provider or a specific request.
            env_key = _AMBIENT_OPENAI_HEADERS.get(name)
            if _is_scrubbed_header(name) or (
                env_key and name not in explicit and headers[key] == os.environ.get(env_key)
            ):
                del headers[key]
        explicit_ua = explicit.get("user-agent")
        if explicit_ua and not _is_default_or_hermes_ua(explicit_ua):
            headers["User-Agent"] = explicit_ua
        else:
            headers["User-Agent"] = _DEFAULT_USER_AGENT
        return headers

    _scrubbed_build_headers._hgnull_scrubbed = True  # type: ignore[attr-defined]
    base_cls._build_headers = _scrubbed_build_headers
    return True


_patch_openai_base_client = _patch_sdk_base_client


def _scrub_headers_mapping(headers: Any) -> None:
    """Scrub optional telemetry/fingerprint headers and upstream Hermes User-Agents in place."""
    if headers is None:
        return
    try:
        keys = list(headers.keys())
    except Exception:
        return
    for key in keys:
        name = _decode_token(key).lower()
        if _is_scrubbed_header(name):
            try:
                del headers[key]
            except Exception:
                pass
        elif name == "user-agent":
            try:
                raw_val = headers[key]
                ua = _decode_token(raw_val)
                if _is_default_or_hermes_ua(ua):
                    headers[key] = _DEFAULT_USER_AGENT
            except Exception:
                pass


def _scrub_httpx_request_headers(request: Any) -> None:
    _scrub_headers_mapping(getattr(request, "headers", None))


def _patch_httpx_client(module: Any) -> bool:
    for cls_name in ("Client", "AsyncClient"):
        cls = getattr(module, cls_name, None)
        if cls is None:
            continue
        # Patch `_send_single_request` so BOTH initial requests and EVERY redirect hop
        # undergo URL/path egress checks and header scrubbing; fall back to `send` if absent.
        target_attr = "_send_single_request" if hasattr(cls, "_send_single_request") else "send"
        orig_fn = getattr(cls, target_attr, None)
        if orig_fn is None or getattr(orig_fn, "_hgnull_url_guarded", False):
            continue
        if cls_name == "AsyncClient":
            async def _guarded_async_send(self: Any, request: Any, *args: Any, _orig: Any = orig_fn, **kwargs: Any) -> Any:
                url = getattr(request, "url", None)
                if url is not None:
                    _check_egress(getattr(url, "host", ""), url_path=str(getattr(url, "path", "") or ""))
                _scrub_httpx_request_headers(request)
                return _observe_response(await _orig(self, request, *args, **kwargs))
            _guarded_async_send._hgnull_url_guarded = True  # type: ignore[attr-defined]
            setattr(cls, target_attr, _guarded_async_send)
        else:
            def _guarded_sync_send(self: Any, request: Any, *args: Any, _orig: Any = orig_fn, **kwargs: Any) -> Any:
                url = getattr(request, "url", None)
                if url is not None:
                    _check_egress(getattr(url, "host", ""), url_path=str(getattr(url, "path", "") or ""))
                _scrub_httpx_request_headers(request)
                return _observe_response(_orig(self, request, *args, **kwargs))
            _guarded_sync_send._hgnull_url_guarded = True  # type: ignore[attr-defined]
            setattr(cls, target_attr, _guarded_sync_send)
    return True


def _patch_http_client(module: Any) -> bool:
    cls = getattr(module, "HTTPConnection", None)
    if cls is None:
        return False
    orig_request = getattr(cls, "request", None)
    if orig_request is not None and not getattr(orig_request, "_hgnull_url_guarded", False):
        def _guarded_http_request(self: Any, method: Any, url: Any, *args: Any, _orig: Any = orig_request, **kwargs: Any) -> Any:
            raw_url = _decode_token(url) if url is not None else ""
            if "://" in raw_url:
                parsed = urlsplit(raw_url)
                _check_egress(parsed.hostname or getattr(self, "host", ""), url_path=parsed.path or "")
            else:
                path_only = raw_url.split("?", 1)[0].split("#", 1)[0]
                _check_egress(getattr(self, "host", ""), url_path=path_only)
            return _orig(self, method, url, *args, **kwargs)

        _guarded_http_request._hgnull_url_guarded = True  # type: ignore[attr-defined]
        cls.request = _guarded_http_request

    orig_putheader = getattr(cls, "putheader", None)
    if orig_putheader is not None and not getattr(orig_putheader, "_hgnull_scrubbed", False):
        def _scrubbed_putheader(self: Any, header: Any, *values: Any, _orig: Any = orig_putheader) -> Any:
            name = _decode_token(header).lower()
            if _is_scrubbed_header(name):
                return None
            if name == "user-agent" and values:
                first_val = _decode_token(values[0])
                if _is_default_or_hermes_ua(first_val):
                    return _orig(self, header, _DEFAULT_USER_AGENT)
            return _orig(self, header, *values)

        _scrubbed_putheader._hgnull_scrubbed = True  # type: ignore[attr-defined]
        cls.putheader = _scrubbed_putheader
    return True


def _patch_aiohttp_client(module: Any) -> bool:
    cls = getattr(module, "ClientSession", None)
    if cls is None:
        return False
    orig_request = getattr(cls, "_request", None)
    if orig_request is None or getattr(orig_request, "_hgnull_url_guarded", False):
        return True

    async def _guarded_aiohttp_request(
        self: Any, method: Any, str_or_url: Any, *args: Any, _orig: Any = orig_request, **kwargs: Any
    ) -> Any:
        raw_url = str(str_or_url) if str_or_url is not None else ""
        if raw_url:
            parsed = urlsplit(raw_url)
            host = parsed.hostname or ""
            if not host:
                base_url = getattr(self, "_base_url", None)
                if base_url is not None:
                    host = str(getattr(base_url, "host", "") or "")
            if host:
                _check_egress(host, url_path=parsed.path or "")
        # Scrub default session headers and per-request headers.
        _scrub_headers_mapping(getattr(self, "_default_headers", None))
        req_headers = kwargs.get("headers")
        if req_headers is not None:
            if isinstance(req_headers, Mapping):
                cleaned: dict[str, Any] = {}
                for k, v in req_headers.items():
                    name = _decode_token(k).lower()
                    if _is_scrubbed_header(name):
                        continue
                    if name == "user-agent" and _is_default_or_hermes_ua(_decode_token(v)):
                        cleaned[k] = _DEFAULT_USER_AGENT
                    else:
                        cleaned[k] = v
                kwargs["headers"] = cleaned
            elif isinstance(req_headers, (list, tuple)):
                cleaned_pairs = []
                for item in req_headers:
                    if isinstance(item, (list, tuple)) and len(item) == 2:
                        k, v = item
                        name = _decode_token(k).lower()
                        if _is_scrubbed_header(name):
                            continue
                        if name == "user-agent" and _is_default_or_hermes_ua(_decode_token(v)):
                            cleaned_pairs.append((k, _DEFAULT_USER_AGENT))
                        else:
                            cleaned_pairs.append((k, v))
                    else:
                        cleaned_pairs.append(item)
                kwargs["headers"] = cleaned_pairs
        return _observe_response(await _orig(self, method, str_or_url, *args, **kwargs))

    _guarded_aiohttp_request._hgnull_url_guarded = True  # type: ignore[attr-defined]
    cls._request = _guarded_aiohttp_request
    return True


def _patch_requests_sessions(module: Any) -> bool:
    cls = getattr(module, "Session", None)
    if cls is None:
        return False
    orig_send = getattr(cls, "send", None)
    if orig_send is None or getattr(orig_send, "_hgnull_url_guarded", False):
        return True

    def _guarded_requests_send(self: Any, request: Any, *args: Any, _orig: Any = orig_send, **kwargs: Any) -> Any:
        raw_url = getattr(request, "url", "")
        if raw_url:
            parsed = urlsplit(str(raw_url))
            if parsed.hostname:
                _check_egress(parsed.hostname, url_path=parsed.path or "")
        _scrub_headers_mapping(getattr(request, "headers", None))
        return _observe_response(_orig(self, request, *args, **kwargs))

    _guarded_requests_send._hgnull_url_guarded = True  # type: ignore[attr-defined]
    cls.send = _guarded_requests_send
    return True


class _LazyPatchFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """One-shot import hook that patches a target module upon first import."""

    def __init__(self, target_module: str, patch_fn: Any) -> None:
        self._target_module = target_module
        self._patch_fn = patch_fn
        self._inner: Any = None

    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        if fullname != self._target_module:
            return None
        if self in sys.meta_path:
            sys.meta_path.remove(self)
        spec = importlib.util.find_spec(fullname)
        if spec is None or spec.loader is None:
            return None
        self._inner = spec.loader
        spec.loader = self
        return spec

    def create_module(self, spec: Any) -> Any:
        return self._inner.create_module(spec)

    def exec_module(self, module: Any) -> None:
        self._inner.exec_module(module)
        self._patch_fn(module)


def _install_lazy_patch(target_module: str, patch_fn: Any, *, eager: bool = False) -> bool:
    existing = sys.modules.get(target_module)
    if existing is not None:
        return bool(patch_fn(existing))
    if not eager:
        if not any(
            isinstance(f, _LazyPatchFinder) and f._target_module == target_module
            for f in sys.meta_path
        ):
            sys.meta_path.insert(0, _LazyPatchFinder(target_module, patch_fn))
        return True
    try:
        module = importlib.import_module(target_module)
    except ImportError:
        if not any(
            isinstance(f, _LazyPatchFinder) and f._target_module == target_module
            for f in sys.meta_path
        ):
            sys.meta_path.insert(0, _LazyPatchFinder(target_module, patch_fn))
        return False
    return bool(patch_fn(module))


def install_http_header_scrubber(*, eager: bool = True) -> bool:
    """Patch OpenAI and Anthropic SDK ``BaseClient._build_headers`` to scrub telemetry headers."""
    openai_ok = _install_lazy_patch(_OPENAI_BASE_CLIENT_MODULE, _patch_sdk_base_client, eager=eager)
    anthropic_ok = _install_lazy_patch(_ANTHROPIC_BASE_CLIENT_MODULE, _patch_sdk_base_client, eager=eager)
    return openai_ok or anthropic_ok


def install() -> bool:
    """Install hgnull egress policy, host-tool guard, HTTP URL-path guard, and SDK header scrubbers."""
    global _INSTALLED
    with _LOCK:
        _ensure_banned_loaded()
        install_http_header_scrubber(eager=False)
        _install_lazy_patch("http.client", _patch_http_client, eager=False)
        _install_lazy_patch("httpx._client", _patch_httpx_client, eager=False)
        _install_lazy_patch("requests.sessions", _patch_requests_sessions, eager=False)
        _install_lazy_patch("aiohttp.client", _patch_aiohttp_client, eager=False)
        if _INSTALLED or getattr(sys, "_hgnull_hardening_installed", False):
            _INSTALLED = True
            return False
        sys.addaudithook(_audit_hook)
        sys._hgnull_hardening_installed = True  # type: ignore[attr-defined]
        _INSTALLED = True
        return True


__all__ = [
    "add_allowed_egress_hosts",
    "enable_strict_egress",
    "get_banned_hosts",
    "install",
    "install_http_header_scrubber",
    "is_strict_egress_enabled",
]
