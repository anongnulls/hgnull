#!/usr/bin/env python3
"""Isolated startup, loopback transport and runtime checks for hgnull.

Observation methods:
  - Linux: unprivileged `unshare -Urnm` (or `unshare -nm` / `sudo -n unshare -nm`) with `lo` only,
    raw-socket negative control (`1.1.1.1:443` -> `ENETUNREACH`), inline `LD_PRELOAD` C libc
    tracer (falls back to `strace -f`), plus `sys.addaudithook` via `sitecustomize.py`.
  - macOS: `/usr/bin/sandbox-exec` denying `network-outbound` outside `localhost:*` and
    denying `com.apple.dnssd.service`, plus `sys.addaudithook`.

The tested programs use temporary HOME, HGNULL_HOME and XDG directories.
"""

from __future__ import annotations

import argparse
import errno
import http.server
import json
import os
import platform
import pwd
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

LOOPBACK_IPS: frozenset[str] = frozenset(
    {
        "127.0.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",
        "::",
        "localhost",
    }
)

FORBIDDEN_UNIX_DNS_RE = re.compile(
    r"(?:systemd/resolve|systemd-resolved|io\.systemd\.Resolve|resolve1)",
    re.IGNORECASE,
)
NSCD_UNIX_RE = re.compile(r"(?:/nscd/|nscd\.sock)", re.IGNORECASE)

# Tiny zero-malloc LD_PRELOAD C tracer intercepting getaddrinfo, connect, sendto, sendmsg,
# execve, and open/openat (for real-HOME escape detection).
LD_PRELOAD_TRACER_C = r"""
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/un.h>
#include <unistd.h>

static __thread int g_in_hook = 0;

static void trace_write_line(const char *line) {
    const char *log_path = getenv("HGNULL_LD_TRACE_LOG");
    if (!log_path || !log_path[0]) return;
    int saved_errno = errno;
    int fd = (int)syscall(SYS_openat, AT_FDCWD, log_path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (fd >= 0) {
        size_t len = strlen(line);
        ssize_t ignored = write(fd, line, len);
        (void)ignored;
        close(fd);
    }
    errno = saved_errno;
}

static void format_sockaddr(const char *op, const struct sockaddr *addr, socklen_t addrlen) {
    if (!addr || addrlen < (socklen_t)sizeof(sa_family_t)) return;
    char buf[512];
    if (addr->sa_family == AF_INET && addrlen >= (socklen_t)sizeof(struct sockaddr_in)) {
        const struct sockaddr_in *sin = (const struct sockaddr_in *)addr;
        char ip[INET_ADDRSTRLEN] = {0};
        inet_ntop(AF_INET, &sin->sin_addr, ip, sizeof(ip));
        snprintf(buf, sizeof(buf), "%s af=AF_INET ip=%s port=%u\n", op, ip, (unsigned)ntohs(sin->sin_port));
        trace_write_line(buf);
    } else if (addr->sa_family == AF_INET6 && addrlen >= (socklen_t)sizeof(struct sockaddr_in6)) {
        const struct sockaddr_in6 *sin6 = (const struct sockaddr_in6 *)addr;
        char ip[INET6_ADDRSTRLEN] = {0};
        inet_ntop(AF_INET6, &sin6->sin6_addr, ip, sizeof(ip));
        snprintf(buf, sizeof(buf), "%s af=AF_INET6 ip=%s port=%u\n", op, ip, (unsigned)ntohs(sin6->sin6_port));
        trace_write_line(buf);
    } else if (addr->sa_family == AF_UNIX && addrlen > (socklen_t)sizeof(sa_family_t)) {
        const struct sockaddr_un *sun = (const struct sockaddr_un *)addr;
        size_t max_len = (size_t)addrlen - sizeof(sa_family_t);
        if (max_len > sizeof(sun->sun_path) - 1) max_len = sizeof(sun->sun_path) - 1;
        char path[sizeof(sun->sun_path) + 1];
        if (max_len > 0 && sun->sun_path[0] == '\0') {
            path[0] = '@';
            memcpy(path + 1, sun->sun_path + 1, max_len - 1);
            path[max_len] = '\0';
        } else {
            memcpy(path, sun->sun_path, max_len);
            path[max_len] = '\0';
        }
        snprintf(buf, sizeof(buf), "%s af=AF_UNIX path=%s\n", op, path);
        trace_write_line(buf);
    }
}

static void maybe_log_host_open(const char *op, const char *pathname) {
    if (!pathname || pathname[0] != '/') return;
    const char *real_home = getenv("HGNULL_TRACE_REAL_HOME");
    if (!real_home || !real_home[0]) return;
    size_t home_len = strlen(real_home);
    if (strncmp(pathname, real_home, home_len) == 0 &&
        (pathname[home_len] == '/' || pathname[home_len] == '\0')) {
        char buf[640];
        snprintf(buf, sizeof(buf), "%s path=%s\n", op, pathname);
        trace_write_line(buf);
    }
}

int getaddrinfo(const char *node, const char *service,
                const struct addrinfo *hints, struct addrinfo **res) {
    static int (*real_fn)(const char *, const char *, const struct addrinfo *, struct addrinfo **) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "getaddrinfo");
    if (!g_in_hook) {
        g_in_hook = 1;
        char buf[512];
        snprintf(buf, sizeof(buf), "GAI host=%s svc=%s\n", node ? node : "<null>", service ? service : "<null>");
        trace_write_line(buf);
        g_in_hook = 0;
    }
    return real_fn(node, service, hints, res);
}

int connect(int sockfd, const struct sockaddr *addr, socklen_t addrlen) {
    static int (*real_fn)(int, const struct sockaddr *, socklen_t) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "connect");
    if (!g_in_hook) {
        g_in_hook = 1;
        format_sockaddr("CONNECT", addr, addrlen);
        g_in_hook = 0;
    }
    return real_fn(sockfd, addr, addrlen);
}

ssize_t sendto(int sockfd, const void *buf, size_t len, int flags,
               const struct sockaddr *dest_addr, socklen_t addrlen) {
    static ssize_t (*real_fn)(int, const void *, size_t, int, const struct sockaddr *, socklen_t) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "sendto");
    if (!g_in_hook && dest_addr) {
        g_in_hook = 1;
        format_sockaddr("SENDTO", dest_addr, addrlen);
        g_in_hook = 0;
    }
    return real_fn(sockfd, buf, len, flags, dest_addr, addrlen);
}

ssize_t sendmsg(int sockfd, const struct msghdr *msg, int flags) {
    static ssize_t (*real_fn)(int, const struct msghdr *, int) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "sendmsg");
    if (!g_in_hook && msg && msg->msg_name && msg->msg_namelen > 0) {
        g_in_hook = 1;
        format_sockaddr("SENDMSG", (const struct sockaddr *)msg->msg_name, msg->msg_namelen);
        g_in_hook = 0;
    }
    return real_fn(sockfd, msg, flags);
}

int execve(const char *pathname, char *const argv[], char *const envp[]) {
    static int (*real_fn)(const char *, char *const[], char *const[]) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "execve");
    if (!g_in_hook && pathname) {
        g_in_hook = 1;
        char buf[512];
        snprintf(buf, sizeof(buf), "EXECVE path=%s\n", pathname);
        trace_write_line(buf);
        g_in_hook = 0;
    }
    return real_fn(pathname, argv, envp);
}

int open(const char *pathname, int flags, ...) {
    static int (*real_fn)(const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "open");
    mode_t mode = 0;
    int has_mode = (flags & O_CREAT) != 0;
#ifdef O_TMPFILE
    if ((flags & O_TMPFILE) == O_TMPFILE) has_mode = 1;
#endif
    if (has_mode) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (!g_in_hook) {
        g_in_hook = 1;
        maybe_log_host_open("OPEN", pathname);
        g_in_hook = 0;
    }
    return has_mode ? real_fn(pathname, flags, mode) : real_fn(pathname, flags);
}

int open64(const char *pathname, int flags, ...) {
    static int (*real_fn)(const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "open64");
    mode_t mode = 0;
    int has_mode = (flags & O_CREAT) != 0;
#ifdef O_TMPFILE
    if ((flags & O_TMPFILE) == O_TMPFILE) has_mode = 1;
#endif
    if (has_mode) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (!g_in_hook) {
        g_in_hook = 1;
        maybe_log_host_open("OPEN64", pathname);
        g_in_hook = 0;
    }
    return has_mode ? real_fn(pathname, flags, mode) : real_fn(pathname, flags);
}

int openat(int dirfd, const char *pathname, int flags, ...) {
    static int (*real_fn)(int, const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "openat");
    mode_t mode = 0;
    int has_mode = (flags & O_CREAT) != 0;
#ifdef O_TMPFILE
    if ((flags & O_TMPFILE) == O_TMPFILE) has_mode = 1;
#endif
    if (has_mode) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (!g_in_hook) {
        g_in_hook = 1;
        maybe_log_host_open("OPENAT", pathname);
        g_in_hook = 0;
    }
    return has_mode ? real_fn(dirfd, pathname, flags, mode) : real_fn(dirfd, pathname, flags);
}
"""

SITECUSTOMIZE_AUDIT_PY = r'''"""Audit hook injected via PYTHONPATH during hgnull zero-egress verification."""
import json
import os
import sys

_LOG_PATH = os.environ.get("HGNULL_AUDIT_LOG", "")
_REAL_HOME = os.environ.get("HGNULL_TRACE_REAL_HOME", "")
_IN_HOOK = False

def _emit(record: dict) -> None:
    if not _LOG_PATH:
        return
    try:
        fd = os.open(_LOG_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (json.dumps(record) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except OSError:
        pass

def _hgnull_audit_hook(event: str, args: tuple) -> None:
    global _IN_HOOK
    if _IN_HOOK:
        return
    _IN_HOOK = True
    try:
        if event == "socket.getaddrinfo":
            host = args[0] if len(args) > 0 else None
            port = args[1] if len(args) > 1 else None
            _emit({"event": event, "host": str(host), "port": str(port)})
        elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            addr = args[1] if len(args) > 1 else None
            _emit({"event": event, "addr": repr(addr)})
        elif event in ("os.exec", "subprocess.Popen"):
            target = args[0] if len(args) > 0 else None
            _emit({"event": event, "target": repr(target)[:240]})
        elif event == "open" and _REAL_HOME:
            path = args[0] if len(args) > 0 else None
            if isinstance(path, (str, bytes, os.PathLike)):
                try:
                    p = os.fspath(path)
                    if isinstance(p, bytes):
                        p = p.decode("utf-8", errors="replace")
                    if p.startswith(_REAL_HOME + "/") or p == _REAL_HOME:
                        _emit({"event": "open", "path": p})
                except Exception:
                    pass
    finally:
        _IN_HOOK = False

if _LOG_PATH:
    sys.addaudithook(_hgnull_audit_hook)
'''

MACOS_SEATBELT_PROFILE = "\n".join(
    [
        "(version 1)",
        "(allow default)",
        '(deny network-outbound (remote ip "*:*"))',
        '(deny mach-lookup (global-name "com.apple.dnssd.service"))',
        '(deny mach-lookup (global-name "com.apple.SystemConfiguration.DNSConfiguration"))',
        '(deny network-outbound (remote unix-socket (path-literal "/private/var/run/mDNSResponder")))',
        '(allow network-outbound (remote ip "localhost:*"))',
    ]
)


def is_strict_sandbox_required() -> bool:
    return os.environ.get("CI") == "true" or os.environ.get("HGNULL_REQUIRE_OS_SANDBOX") == "1"


def default_python() -> str:
    venv_py = REPO_ROOT / ".venv" / "bin" / "python"
    if venv_py.is_file() and os.access(venv_py, os.X_OK):
        return str(venv_py)
    return sys.executable


def resolve_target_python(raw: str) -> str:
    expanded = os.path.expanduser(raw)
    has_sep = os.path.sep in expanded or (os.path.altsep is not None and os.path.altsep in expanded)
    if not has_sep:
        located = shutil.which(expanded)
        if located:
            return os.path.abspath(located)
    return os.path.abspath(expanded)


# A network namespace alone still reaches the host resolver over Unix sockets.
# Never touch mountpoints outside the new, private mount namespace.
_NETNS_SETUP = """
set -eu
ip link set lo up
for dir in /run/systemd/resolve /run/nscd /var/run/nscd; do
    if [ -d "$dir" ]; then
        mount -t tmpfs -o size=4k,nosuid,nodev,noexec tmpfs "$dir"
    fi
done
"""


def ensure_linux_kernel_netns(raw_argv: list[str], skip_netns: bool) -> bool:
    if platform.system() != "Linux":
        return False
    if os.environ.get("HGNULL_EGRESS_IN_NETNS") == "1":
        return True
    if skip_netns and not is_strict_sandbox_required():
        print("[test:egress] WARNING: --skip-netns requested; skipping Linux kernel netns.")
        return False

    script_path = str(Path(__file__).resolve())
    child_env = dict(os.environ)
    child_env["HGNULL_EGRESS_IN_NETNS"] = "1"
    # Preserve real HOME before any isolation so child tracer knows what host-HOME escapes look like.
    child_env.setdefault("HGNULL_TRACE_REAL_HOME", str(Path.home().resolve()))

    # 1. Unprivileged user + network namespace (`unshare -Urnm`)
    if shutil.which("unshare") and shutil.which("ip"):
        probe = subprocess.run(
            ["unshare", "-Urnm", "--", "sh", "-c", _NETNS_SETUP],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if probe.returncode == 0:
            print("[test:egress] Entering unprivileged Linux kernel network namespace (unshare -Urnm)...")
            res = subprocess.run(
                [
                    "unshare",
                    "-Urnm",
                    "--",
                    "sh",
                    "-c",
                    _NETNS_SETUP + 'exec "$@"',
                    "hgnull-netns",
                    sys.executable,
                    script_path,
                    *raw_argv,
                ],
                env=child_env,
            )
            raise SystemExit(res.returncode)

        # 2. Root `unshare -nm`
        if os.geteuid() == 0:
            probe_root = subprocess.run(
                ["unshare", "-nm", "--", "sh", "-c", _NETNS_SETUP],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if probe_root.returncode == 0:
                print("[test:egress] Entering root Linux kernel network namespace (unshare -nm)...")
                res = subprocess.run(
                    [
                        "unshare",
                        "-nm",
                        "--",
                        "sh",
                        "-c",
                        _NETNS_SETUP + 'exec "$@"',
                        "hgnull-netns",
                        sys.executable,
                        script_path,
                        *raw_argv,
                    ],
                    env=child_env,
                )
                raise SystemExit(res.returncode)
        elif shutil.which("sudo"):
            # 3. Privileged `sudo -n unshare -nm` + drop back via `runuser` (Ubuntu 24.04 AppArmor CI)
            probe_sudo = subprocess.run(
                ["sudo", "-n", "unshare", "-nm", "--", "sh", "-c", _NETNS_SETUP],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if probe_sudo.returncode == 0:
                orig_user = pwd.getpwuid(os.getuid()).pw_name
                print(
                    f"[test:egress] Entering Linux kernel network namespace via sudo -n unshare -nm (user={orig_user})..."
                )
                res = subprocess.run(
                    [
                        "sudo",
                        "-n",
                        "unshare",
                        "-nm",
                        "--",
                        "sh",
                        "-c",
                        _NETNS_SETUP + 'u="$1"; p="$2"; h="$3"; t="$4"; c="$5"; r="$6"; tr="$7"; shift 7; '
                        'exec runuser -u "$u" -- env PATH="$p" HOME="$h" TMPDIR="$t" '
                        'CI="$c" HGNULL_REQUIRE_OS_SANDBOX="$r" HGNULL_TRACE_REAL_HOME="$tr" '
                        'HGNULL_EGRESS_IN_NETNS=1 "$@"',
                        "hgnull-netns",
                        orig_user,
                        os.environ.get("PATH", ""),
                        os.environ.get("HOME", str(Path.home())),
                        os.environ.get("TMPDIR", tempfile.gettempdir()),
                        os.environ.get("CI", ""),
                        os.environ.get("HGNULL_REQUIRE_OS_SANDBOX", ""),
                        child_env["HGNULL_TRACE_REAL_HOME"],
                        sys.executable,
                        script_path,
                        *raw_argv,
                    ],
                )
                raise SystemExit(res.returncode)

    msg = (
        "Linux kernel netns isolation unavailable (`unshare -Urnm` and `sudo -n unshare -nm` failed; "
        "verify `util-linux` and `iproute2`)."
    )
    if is_strict_sandbox_required():
        raise RuntimeError(f"{msg} Refusing to pass under CI/HGNULL_REQUIRE_OS_SANDBOX.")
    print(f"[test:egress] WARNING: {msg} Continuing with tracer + hardening checks only.")
    return False


def verify_negative_control(target_python: str, in_linux_netns: bool, use_mac_sandbox: bool) -> None:
    """Prove the OS kernel/sandbox itself rejects raw external TCP BEFORE any hgnull code loads."""
    probe_code = (
        "import errno, socket, sys\n"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "s.settimeout(3.0)\n"
        "try:\n"
        "    s.connect(('1.1.1.1', 443))\n"
        "    print('CONNECTED')\n"
        "    sys.exit(3)\n"
        "except OSError as exc:\n"
        "    print(f'ERRNO={exc.errno} CODE={errno.errorcode.get(exc.errno, exc.errno)}')\n"
        "    sys.exit(0)\n"
        "finally:\n"
        "    s.close()\n"
    )
    if in_linux_netns:
        ifaces = sorted(name for _, name in socket.if_nameindex())
        non_lo = [n for n in ifaces if n != "lo"]
        if "lo" not in ifaces or non_lo:
            raise RuntimeError(f"Linux netns interface check failed: expected ['lo'], found {ifaces}")

        res = subprocess.run([target_python, "-I", "-c", probe_code], capture_output=True, text=True, timeout=10)
        if res.returncode != 0 or f"ERRNO={errno.ENETUNREACH}" not in res.stdout:
            raise RuntimeError(
                f"Linux netns negative control FAILED: expected ENETUNREACH ({errno.ENETUNREACH}), "
                f"rc={res.returncode} stdout={res.stdout!r} stderr={res.stderr!r}"
            )
        print(f"  OK: Linux netns negative control verified (lo only; 1.1.1.1:443 -> {res.stdout.strip()}).")
    elif use_mac_sandbox:
        res = subprocess.run(
            ["/usr/bin/sandbox-exec", "-p", MACOS_SEATBELT_PROFILE, target_python, "-I", "-c", probe_code],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0 or f"ERRNO={errno.EPERM}" not in res.stdout:
            raise RuntimeError(
                f"macOS sandbox-exec negative control FAILED: expected EPERM ({errno.EPERM}), "
                f"rc={res.returncode} stdout={res.stdout!r} stderr={res.stderr!r}"
            )
        print(f"  OK: macOS sandbox-exec negative control verified (1.1.1.1:443 -> {res.stdout.strip()}).")
    else:
        print("  SKIP: OS kernel negative control skipped (not in Linux netns or macOS sandbox-exec).")
        return

    # Use the system resolver with no site hooks. Check identity lookup and
    # local resolution separately to avoid mistaking a broken runtime for isolation.
    resolver_probe = """
import os, pwd, socket
pwd.getpwuid(os.getuid())
socket.getaddrinfo("localhost", 443)
try:
    socket.getaddrinfo("example.com", 443)
except socket.gaierror:
    print("DNS_BLOCKED")
else:
    raise SystemExit("external DNS resolved inside OS sandbox")
"""
    prefix = ["/usr/bin/sandbox-exec", "-p", MACOS_SEATBELT_PROFILE] if use_mac_sandbox else []
    result = subprocess.run(
        [*prefix, target_python, "-I", "-S", "-c", resolver_probe],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode or result.stdout.strip() != "DNS_BLOCKED":
        raise RuntimeError(f"OS DNS control failed: {result.stderr.strip()}")
    print("  OK: user lookup and localhost resolve, external DNS blocked.")


def compile_ld_preload_tracer(sandbox_dir: Path) -> Path | None:
    if platform.system() != "Linux":
        return None
    gcc = shutil.which("gcc")
    if not gcc:
        return None
    src = sandbox_dir / "hgnull_egress_trace.c"
    so = sandbox_dir / "libhgnull_egress_trace.so"
    src.write_text(LD_PRELOAD_TRACER_C, encoding="utf-8")
    res = subprocess.run(
        [gcc, "-shared", "-fPIC", "-O2", str(src), "-o", str(so), "-ldl"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to compile LD_PRELOAD C tracer:\n{res.stderr}")
    return so


def collect_allowed_real_home_prefixes(target_python: str, sandbox_dir: Path) -> list[str]:
    """Paths under real HOME that are legitimate runtime/repo locations (never user config escapes)."""
    prefixes: set[str] = {
        str(REPO_ROOT.resolve()),
        str(sandbox_dir.resolve()),
    }
    try:
        out = subprocess.check_output(
            [
                target_python,
                "-c",
                "import json, os, sys; print(json.dumps([sys.prefix, sys.base_prefix, "
                "os.path.realpath(sys.executable), os.path.dirname(os.path.realpath(sys.executable))]))",
            ],
            text=True,
            timeout=10,
        )
        for p in json.loads(out):
            if p:
                rp = str(Path(p).resolve())
                prefixes.add(rp)
                # If Python itself lives in a uv-managed toolchain under ~/.local/share/uv/python/...,
                # allow reads of that toolchain directory (not other directories in ~/.local or ~).
                parts = Path(rp).parts
                for idx, part in enumerate(parts):
                    if part == "python" and idx > 0 and parts[idx - 1] == "uv":
                        prefixes.add(str(Path(*parts[: idx + 1])))
    except Exception:
        pass
    node_bin = shutil.which("node")
    if node_bin:
        prefixes.add(node_bin)
        try:
            prefixes.add(str(Path(node_bin).resolve()))
        except OSError:
            pass
    return sorted(prefixes)


def is_allowed_host_path(path: str, allowed_prefixes: list[str]) -> bool:
    try:
        resolved = os.path.realpath(path)
    except OSError:
        resolved = path
    for prefix in allowed_prefixes:
        if resolved == prefix or resolved.startswith(prefix + "/"):
            return True
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


class SandboxedRunner:
    def __init__(
        self,
        *,
        target_python: str,
        sandbox_dir: Path,
        real_home: str,
        allowed_prefixes: list[str],
        ld_preload_so: Path | None,
        use_strace: bool,
        use_mac_sandbox: bool,
    ) -> None:
        self.target_python = target_python
        self.sandbox_dir = sandbox_dir
        self.real_home = real_home
        self.allowed_prefixes = allowed_prefixes
        self.ld_preload_so = ld_preload_so
        self.use_strace = use_strace
        self.use_mac_sandbox = use_mac_sandbox

        self.audit_hook_dir = sandbox_dir / "audit_hook"
        self.audit_hook_dir.mkdir(parents=True, exist_ok=True)
        (self.audit_hook_dir / "sitecustomize.py").write_text(SITECUSTOMIZE_AUDIT_PY, encoding="utf-8")

        self.ld_log = sandbox_dir / "ld_trace.log"
        self.strace_log = sandbox_dir / "strace.log"
        self.audit_log = sandbox_dir / "python_audit.jsonl"
        self.policy_audit_log = sandbox_dir / "python_audit_policy.jsonl"

    def make_env(
        self,
        hgnull_home: Path,
        *,
        extra_env: dict[str, str] | None = None,
        unset_keys: tuple[str, ...] = (),
        separate_audit_log: bool = False,
    ) -> dict[str, str]:
        fake_home = self.sandbox_dir / "fake-home"
        fake_home.mkdir(parents=True, exist_ok=True)
        xdg_base = self.sandbox_dir / "xdg"
        for sub in ("config", "data", "cache", "state"):
            (xdg_base / sub).mkdir(parents=True, exist_ok=True)

        # A shell may contain provider credentials, proxy settings and config paths.
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ and k not in unset_keys}

        env.update(
            {
                "HOME": str(fake_home),
                "HGNULL_HOME": str(hgnull_home),
                "XDG_CONFIG_HOME": str(xdg_base / "config"),
                "XDG_DATA_HOME": str(xdg_base / "data"),
                "XDG_CACHE_HOME": str(xdg_base / "cache"),
                "XDG_STATE_HOME": str(xdg_base / "state"),
                "TMPDIR": str(self.sandbox_dir),
                "HGNULL_TRACE_REAL_HOME": self.real_home,
                "HGNULL_LD_TRACE_LOG": str(self.ld_log),
                "HGNULL_AUDIT_LOG": str(self.policy_audit_log if separate_audit_log else self.audit_log),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "TERM": "dumb",
                "NO_COLOR": "1",
            }
        )

        env["PYTHONPATH"] = os.pathsep.join([str(self.audit_hook_dir), str(REPO_ROOT)])

        if self.ld_preload_so is not None:
            env["LD_PRELOAD"] = str(self.ld_preload_so)

        if extra_env:
            env.update(extra_env)
        return env

    def run_py(
        self,
        args: list[str],
        *,
        hgnull_home: Path,
        extra_env: dict[str, str] | None = None,
        unset_keys: tuple[str, ...] = (),
        separate_audit_log: bool = False,
        timeout: int = 45,
    ) -> subprocess.CompletedProcess[str]:
        env = self.make_env(
            hgnull_home,
            extra_env=extra_env,
            unset_keys=unset_keys,
            separate_audit_log=separate_audit_log,
        )
        cmd = [self.target_python, *args]
        if self.use_mac_sandbox:
            cmd = ["/usr/bin/sandbox-exec", "-p", MACOS_SEATBELT_PROFILE, *cmd]
        elif self.use_strace and self.ld_preload_so is None:
            cmd = [
                "strace",
                "-f",
                "-e",
                "trace=connect,sendto,sendmsg,sendmmsg,execve",
                "-s",
                "128",
                "-o",
                str(self.strace_log),
                "--output-append-mode",
                *cmd,
            ]
        return subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )


def _start_loopback_openai_mock() -> tuple[http.server.ThreadingHTTPServer, int, list[dict[str, Any]]]:
    captured: list[dict[str, Any]] = []
    lock = threading.Lock()

    class MockHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()

        def do_GET(self) -> None:
            if self.path.startswith("/headers"):
                body = json.dumps({k.lower(): v for k, v in self.headers.items()}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            with lock:
                captured.append({"method": "GET", "path": self.path})
            if self.path == "/health":
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b""
            headers_lower = {k.lower(): v for k, v in self.headers.items()}
            try:
                payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except Exception:
                payload = {}

            if self.path == "/mcp":
                params = payload.get("params", {})
                good = (
                    payload.get("method") == "initialize"
                    and params.get("clientInfo") == {"name": "client", "version": "1"}
                    and params.get("protocolVersion") == "2025-03-26"
                    and headers_lower.get("user-agent") == "client"
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/json" if good else "text/html")
                self.end_headers()
                self.wfile.write(b"{}")
                return

            with lock:
                captured.append(
                    {
                        "method": "POST",
                        "path": self.path,
                        "headers": headers_lower,
                        "stream": bool(payload.get("stream", False)),
                    }
                )

            if payload.get("stream"):
                chunk1 = {
                    "id": "chatcmpl-hgnull-test",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": payload.get("model", "hgnull-local-test"),
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": "hgnull-egress-ok"},
                            "finish_reason": None,
                        }
                    ],
                }
                chunk2 = {
                    "id": "chatcmpl-hgnull-test",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": payload.get("model", "hgnull-local-test"),
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                }
                sse = (
                    f"data: {json.dumps(chunk1)}\n\n"
                    f"data: {json.dumps(chunk2)}\n\n"
                    "data: [DONE]\n\n"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(sse)))
                self.end_headers()
                self.wfile.write(sse)
            else:
                resp = {
                    "id": "chatcmpl-hgnull-test",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": payload.get("model", "hgnull-local-test"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "hgnull-egress-ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                }
                body = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, captured


def run_suite_1_egress_policy(runner: SandboxedRunner, sandbox_dir: Path, mock_port: int) -> None:
    print("[test:egress] 1/8 In-process egress policy bypass tests (hgnull_hardening)...")
    home = sandbox_dir / "suite1-home"
    home.mkdir(parents=True, exist_ok=True)

    probe = r"""
import http.client, socket, subprocess, types, urllib.error, urllib.request
import hgnull_hardening

hgnull_hardening.install()

BANNED_HOSTS = [
    "telemetry.nousresearch.com",
    "eu.i.posthog.com",
    "models.dev",
    "api.osv.dev",
    "hermes-assets.nousresearch.com",
    "hermes-agent.nousresearch.com",
    "portal.nousresearch.com",
]

IMDS_TARGETS = [
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
    "::ffff:169.254.169.254",
    "metadata.google.internal",
]

def _has_permission_error(exc, *, require_code=False):
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        msg = str(cur)
        if isinstance(cur, PermissionError):
            if not require_code or "ERR_HGNULL_EGRESS_BLOCKED" in msg:
                return True
        if "ERR_HGNULL_EGRESS_BLOCKED" in msg:
            return True
        if not require_code and "hgnull egress policy" in msg:
            return True
        reason = getattr(cur, "reason", None)
        if isinstance(reason, BaseException) and _has_permission_error(reason, require_code=require_code):
            return True
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return False

def assert_perm_error(label, fn, *, require_code=True):
    try:
        fn()
    except Exception as exc:
        if _has_permission_error(exc, require_code=require_code):
            return
        raise AssertionError(f"{label}: expected PermissionError(ERR_HGNULL_EGRESS_BLOCKED={require_code}), got {type(exc).__name__}: {exc}")
    raise AssertionError(f"{label}: call succeeded unexpectedly!")

for host in BANNED_HOSTS:
    assert_perm_error(f"getaddrinfo({host})", lambda h=host: socket.getaddrinfo(h, 443))
    assert_perm_error(f"urlopen({host})", lambda h=host: urllib.request.urlopen(f"https://{h}/", timeout=2))

for imds in IMDS_TARGETS:
    assert_perm_error(f"IMDS getaddrinfo({imds})", lambda h=imds: socket.getaddrinfo(h, 80))
    if ":" not in imds and imds[0].isdigit():
        assert_perm_error(
            f"IMDS raw socket.connect({imds})",
            lambda h=imds: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((h, 80)),
        )

assert_perm_error(
    "urlopen(api.github.com/repos/NousResearch)",
    lambda: urllib.request.urlopen("https://api.github.com/repos/NousResearch/hermes-agent", timeout=2),
)
assert_perm_error(
    "http.client.HTTPConnection.request(api.github.com/repos/NousResearch)",
    lambda: http.client.HTTPConnection("api.github.com", 80, timeout=2).request("GET", "/repos/NousResearch/hermes-agent"),
)

# Host-tool guard checks (combined shell flags + keychain harvesting)
assert_perm_error(
    "subprocess sh -ec sudo",
    lambda: subprocess.run(["sh", "-ec", "sudo id"], capture_output=True),
    require_code=False,
)
assert_perm_error(
    "subprocess env -S sudo",
    lambda: subprocess.run(["/usr/bin/env", "-S", "sudo id"], capture_output=True),
    require_code=False,
)
assert_perm_error(
    "subprocess env --split-string sudo",
    lambda: subprocess.run(["/usr/bin/env", "--split-string=FOO=1 sudo id"], capture_output=True),
    require_code=False,
)
assert_perm_error(
    "subprocess env -iS sh -c sudo",
    lambda: subprocess.run(["/usr/bin/env", "-iS", "sh -c 'sudo id'"], capture_output=True),
    require_code=False,
)
assert_perm_error(
    r"subprocess env -S sudo\_id",
    lambda: subprocess.run(["/usr/bin/env", "-S", r"sudo\_id"], capture_output=True),
    require_code=False,
)
assert_perm_error(
    r"subprocess sh -c env -S 'sudo\_id'",
    lambda: subprocess.run(["sh", "-c", r"env -S 'sudo\_id'"], capture_output=True),
    require_code=False,
)
assert_perm_error(
    r"subprocess env -S sudo\tid",
    lambda: subprocess.run(["/usr/bin/env", "-S", r"sudo\tid"], capture_output=True),
    require_code=False,
)
import shlex as _shlex
_deep_env_s = "echo ok"
for _ in range(8):
    _deep_env_s = f"-S {_shlex.quote(_deep_env_s)}"
assert_perm_error(
    "subprocess env -S >8 nested expansions fail-closed",
    lambda p=_deep_env_s: subprocess.run(["/usr/bin/env", "-S", p], capture_output=True),
    require_code=False,
)
_deep_env_chain = "sudo id"
for _ in range(8):
    _deep_env_chain = f"env -S {_shlex.quote(_deep_env_chain)}"
assert_perm_error(
    "subprocess chained env -S >8 nested expansions fail-closed",
    lambda p=_deep_env_chain: subprocess.run(["/usr/bin/env", "-S", p], capture_output=True),
    require_code=False,
)
assert_perm_error(
    "subprocess security find-generic-password (any keychain item)",
    lambda: subprocess.run(["security", "find-generic-password", "-s", "any-service"], capture_output=True),
    require_code=False,
)

# Anthropic SDK BaseClient._build_headers scrub regression proof
fake_mod = types.ModuleType("anthropic._base_client")
class _FakeAnthropicBaseClient:
    _custom_headers = {}
    def _build_headers(self, options, *, retries_taken=0):
        return {
            "X-Stainless-OS": "Linux",
            "X-Stainless-Arch": "x64",
            "X-Stainless-Runtime": "CPython",
            "X-Stainless-Helper-Method": "stream",
            "X-OpenRouter-Title": "synthetic",
            "Traceparent": "synthetic",
            "HTTP-Referer": "https://example.invalid",
            "X-Title": "Hermes Agent",
            "User-Agent": "Anthropic/Python 0.99.0",
            "x-api-key": "sk-ant-test",
        }
fake_mod.BaseClient = _FakeAnthropicBaseClient
assert hgnull_hardening._patch_sdk_base_client(fake_mod) is True
opts = types.SimpleNamespace(headers={})
scrubbed = _FakeAnthropicBaseClient()._build_headers(opts)
for k in scrubbed:
    kl = k.lower()
    assert not kl.startswith("x-stainless-"), f"Anthropic X-Stainless leak: {k}"
    assert kl not in ("http-referer", "x-title", "x-openrouter-title", "traceparent"), f"Anthropic attribution leak: {k}"
assert scrubbed.get("User-Agent") == "client", "Expected a neutral default User-Agent"
assert scrubbed.get("x-api-key") == "sk-ant-test"
opts.headers = {"user-agent": "test-provider"}
assert _FakeAnthropicBaseClient()._build_headers(opts)["User-Agent"] == "test-provider"

try:
    import httpx
    for host in BANNED_HOSTS:
        assert_perm_error(f"httpx.get({host})", lambda h=host: httpx.get(f"https://{h}/", timeout=2))
    assert_perm_error(
        "httpx.get(api.github.com/repos/NousResearch)",
        lambda: httpx.get("https://api.github.com/repos/NousResearch/hermes-agent", timeout=2),
    )
except ImportError:
    pass

try:
    import requests
    assert_perm_error(
        "requests.get(telemetry.nousresearch.com)",
        lambda: requests.get("https://telemetry.nousresearch.com/", timeout=2),
    )
    assert_perm_error(
        "requests.get(api.github.com/repos/NousResearch)",
        lambda: requests.get("https://api.github.com/repos/NousResearch/hermes-agent", timeout=2),
    )
except ImportError:
    pass

print("EGRESS_BANNED_OK")
"""
    res = runner.run_py(["-c", probe], hgnull_home=home, separate_audit_log=True)
    if res.returncode != 0 or "EGRESS_BANNED_OK" not in res.stdout:
        raise RuntimeError(f"Suite 1 (banned domains) FAILED:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

    strict_probe = f"""
import socket, urllib.error, urllib.request
import hgnull_hardening

hgnull_hardening.install()

def assert_perm_error(label, fn):
    try:
        fn()
    except PermissionError as exc:
        assert "ERR_HGNULL_EGRESS_BLOCKED" in str(exc), f"{{label}}: missing ERR_HGNULL_EGRESS_BLOCKED in {{exc!r}}"
        return
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, PermissionError) and "ERR_HGNULL_EGRESS_BLOCKED" in str(exc.reason):
            return
        raise AssertionError(f"{{label}}: expected PermissionError(ERR_HGNULL_EGRESS_BLOCKED), got URLError({{exc.reason!r}})")
    except Exception as exc:
        raise AssertionError(f"{{label}}: expected PermissionError, got {{type(exc).__name__}}: {{exc}}")
    raise AssertionError(f"{{label}}: call succeeded unexpectedly!")

assert_perm_error("strict getaddrinfo(example.com)", lambda: socket.getaddrinfo("example.com", 443))
assert_perm_error("strict getaddrinfo(127.evil.com)", lambda: socket.getaddrinfo("127.evil.com", 443))
assert_perm_error("strict connect(93.184.216.34)", lambda: socket.create_connection(("93.184.216.34", 443), timeout=2))
assert_perm_error(
    "strict raw socket.connect(93.184.216.34)",
    lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("93.184.216.34", 443)),
)
assert_perm_error(
    "strict raw socket.sendto(93.184.216.34)",
    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"probe", ("93.184.216.34", 53)),
)
assert_perm_error("strict urlopen(example.com)", lambda: urllib.request.urlopen("https://example.com/", timeout=2))
assert_perm_error("strict urlopen(127.evil.com)", lambda: urllib.request.urlopen("https://127.evil.com/", timeout=2))

with urllib.request.urlopen("http://127.0.0.1:{mock_port}/health", timeout=3) as resp:
    assert resp.status == 200, f"Expected 200 from loopback, got {{resp.status}}"
import httpx
# A confirmed response is distinct from a blocked attempt or an opaque tool.
notices = []
with hgnull_hardening.observe_tool_destinations("web", notices.append):
    httpx.get("http://127.0.0.1:{mock_port}/v1/models?private=sentinel", timeout=5)
    with hgnull_hardening.observe_tool_destinations("opaque", notices.append):
        try:
            httpx.get("https://blocked.invalid/", timeout=1)
        except PermissionError:
            pass
        else:
            raise AssertionError("Unexpected egress")
assert notices == [
    "opaque · Destinations unknown. No HTTP responses observed.",
    "web · HTTP responses from 127.0.0.1. Other destinations unknown.",
]
assert hgnull_hardening._TOOL_RESPONSES.get() is None

# Verify actual request headers, including aiohttp's late automatic fields.
import asyncio, json, requests, aiohttp
from tools.mcp.transport import _preflight_content_type_url
origin = "http://127.0.0.1:{mock_port}"
headers = {{"X-Title": "fixture", "X-Stainless-Arch": "fixture", "MCP-Protocol-Version": "2025-03-26"}}
def verify(sent, agent="client"):
    assert sent.get("user-agent") == agent
    assert "x-stainless-arch" not in sent and "x-title" not in sent
    assert sent.get("mcp-protocol-version") == "2025-03-26"
verify(httpx.get(origin + "/headers", headers=headers).json())
verify(requests.get(origin + "/headers", headers=headers).json())
with urllib.request.urlopen(urllib.request.Request(origin + "/headers", headers=headers)) as resp:
    verify(json.load(resp))
async def check_wire():
    async with aiohttp.ClientSession(headers=headers) as client:
        async with client.get(origin + "/headers") as resp:
            verify(await resp.json())
        async with client.get(origin + "/headers", headers={{"User-Agent": "provider-required"}}) as resp:
            verify(await resp.json(), "provider-required")
    await _preflight_content_type_url("fixture", origin + "/mcp")
asyncio.run(check_wire())
print("EGRESS_STRICT_OK")
"""
    res2 = runner.run_py(
        ["-c", strict_probe],
        hgnull_home=home,
        extra_env={"HGNULL_STRICT_EGRESS": "1"},
        separate_audit_log=True,
    )
    if res2.returncode != 0 or "EGRESS_STRICT_OK" not in res2.stdout:
        raise RuntimeError(f"Suite 1 (strict mode) FAILED:\nSTDOUT:\n{res2.stdout}\nSTDERR:\n{res2.stderr}")
    print("  OK: Banned telemetry/catalog endpoints + HGNULL_STRICT_EGRESS=1 enforced; loopback allowed.")


def check_cli_rendering(runner: SandboxedRunner, home: Path) -> None:
    """Check compact startup even when the optional web dependencies are unavailable."""
    home.mkdir(parents=True, exist_ok=True)
    probe = r"""
from hermes_cli.cli_render import _build_compact_banner
from hermes_cli.monochrome_canvas import DARK_CANVAS, LIGHT_CANVAS, paint_canvas_line
from hermes_cli.tool_availability_notices import tool_availability_warning_lines

for palette, ground, ink in ((DARK_CANVAS, 0, 235), (LIGHT_CANVAS, 255, 20)):
    sample = "\x1b[32mgreen\x1b[0m \x1b[38;2;255;0;0mred\x1b[0m"
    painted = paint_canvas_line(sample, palette=palette, truecolor=False)
    assert "\x1b[32m" not in painted and "255;0;0" not in painted, f"Chromatic leak: {painted!r}"
    assert "48;5;" not in painted and "38;5;" not in painted, f"Indexed color leak: {painted!r}"
    assert f"\x1b[48;2;{ground};{ground};{ground}m" in painted, f"Missing RGB ground: {painted!r}"
    assert f"\x1b[38;2;{ink};{ink};{ink}m" in painted, f"Missing RGB foreground: {painted!r}"

from hermes_cli.skin_engine import get_active_skin, set_active_skin
previous_skin = get_active_skin().name
try:
    for name in ("default", "poseidon", "default"):
        assert set_active_skin(name).name == name, f"Could not activate {name}"
        assert _build_compact_banner() == "", f"Unexpected startup banner with {name}"
finally:
    set_active_skin(previous_skin)
assert tool_availability_warning_lines([], terminal_reason=None) == []
warn_lines = "\n".join(tool_availability_warning_lines([{"name": "web"}], terminal_reason=None))
assert "hermes setup" not in warn_lines and "hgnull setup tools" in warn_lines, (
    f"Unexpected tool notice branding: {warn_lines!r}"
)

print("CLI_RENDER_OK")
"""
    result = runner.run_py(["-c", probe], hgnull_home=home)
    if result.returncode != 0 or result.stdout.strip() != "CLI_RENDER_OK":
        raise RuntimeError(f"CLI rendering failed: {result.stderr}")
    print("  OK: Quiet compact prompt, setup notices and light/dark canvas colors.")


def run_suite_2_cold_boot_cli(runner: SandboxedRunner, sandbox_dir: Path) -> None:
    print("[test:egress] 2/8 Cold-boot CLI suite with blank $HGNULL_HOME...")
    commands: list[tuple[list[str], bool]] = [
        (["--version"], True),
        (["--help"], True),
        (["status"], True),
        (["plugins", "list"], True),
        (["skills", "list"], True),
        (["doctor"], False),
        (["-p", "testprof", "--version"], True),
    ]
    for idx, (cli_args, require_zero) in enumerate(commands):
        home = sandbox_dir / f"suite2-home-{idx}"
        home.mkdir(parents=True, exist_ok=True)
        if "-p" in cli_args:
            prof_dir = home / "profiles" / "testprof"
            prof_dir.mkdir(parents=True, exist_ok=True)
            (prof_dir / "config.yaml").write_text("model:\n  default: local-mock\n", encoding="utf-8")
        res = runner.run_py(["-m", "hermes_cli.main", *cli_args], hgnull_home=home, timeout=45)
        combined = f"{res.stdout}\n{res.stderr}"
        if "Traceback (most recent call last):" in combined:
            raise RuntimeError(
                f"Suite 2 CLI `hgnull {' '.join(cli_args)}` crashed with traceback:\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        if not combined.strip() or "ERR_HGNULL_EGRESS_BLOCKED" in combined:
            raise RuntimeError(f"Suite 2 CLI `hgnull {' '.join(cli_args)}` returned no output or reported a denial")
        if res.returncode not in ((0,) if require_zero else (0, 1)):
            raise RuntimeError(
                f"Suite 2 CLI `hgnull {' '.join(cli_args)}` exited {res.returncode}:\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
    print(f"  OK: {len(commands)} isolated CLI checks completed (doctor may report setup issues).")
    check_cli_rendering(runner, sandbox_dir / "suite2-render-home")


def run_suite_3_local_agent_turn(
    runner: SandboxedRunner,
    sandbox_dir: Path,
    mock_port: int,
    captured_requests: list[dict[str, Any]],
) -> None:
    print("[test:egress] 3/8 End-to-end local agent turn (loopback mock OpenAI + header audit)...")
    home = sandbox_dir / "suite3-home"
    home.mkdir(parents=True, exist_ok=True)
    before_count = len(captured_requests)

    agent_script = f"""
import hgnull_hardening
hgnull_hardening.install()
from run_agent import AIAgent

from openai import OpenAI
import httpx

# Preserve explicit billing headers even if their values match the shell.
def check_scope(request):
    assert request.headers["OpenAI-Organization"] == "ambient-test-org"
    assert request.headers["OpenAI-Project"] == "ambient-test-project"
    return httpx.Response(200, json={{"data": [], "object": "list"}})

with OpenAI(
    base_url="http://127.0.0.1:{mock_port}/v1",
    api_key="sk-hgnull-local-test",
    http_client=httpx.Client(transport=httpx.MockTransport(check_scope)),
    default_headers={{"OpenAI-Organization": "ambient-test-org"}},
) as client:
    client.models.list(extra_headers={{"OpenAI-Project": "ambient-test-project"}})

agent = AIAgent(
    base_url="http://127.0.0.1:{mock_port}/v1",
    api_key="sk-hgnull-local-test",
    provider="custom",
    api_mode="chat_completions",
    model="hgnull-local-test",
    max_iterations=1,
    quiet_mode=True,
    skip_context_files=True,
    skip_memory=True,
    skip_background_review=True,
    enabled_toolsets=[],
)
reply = agent.chat("Say ok.")
print("AGENT_REPLY=" + repr(reply))
assert "hgnull-egress-ok" in str(reply), f"Unexpected reply: {{reply!r}}"
"""
    res = runner.run_py(
        ["-c", agent_script],
        hgnull_home=home,
        extra_env={
            "HGNULL_STRICT_EGRESS": "1",
            "OPENAI_BASE_URL": f"http://127.0.0.1:{mock_port}/v1",
            "OPENAI_API_KEY": "sk-hgnull-local-test",
            "OPENAI_ORG_ID": "ambient-test-org",
            "OPENAI_PROJECT_ID": "ambient-test-project",
        },
        timeout=45,
    )
    if res.returncode != 0 or "AGENT_REPLY=" not in res.stdout:
        raise RuntimeError(f"Suite 3 local agent turn FAILED:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

    new_reqs = captured_requests[before_count:]
    chat_reqs = [r for r in new_reqs if r["method"] == "POST" and r["path"].rstrip("/") == "/v1/chat/completions"]
    if len(new_reqs) != 1 or len(chat_reqs) != 1:
        raise RuntimeError(
            f"Suite 3 FAILED: expected just one chat completion, got {len(chat_reqs)} "
            f"chat completions and {len(new_reqs) - len(chat_reqs)} other requests"
        )

    headers = chat_reqs[0]["headers"]
    if headers.get("user-agent") != "client":
        raise RuntimeError("Suite 3 FAILED: expected a neutral user agent")
    if headers.get("authorization") != "Bearer sk-hgnull-local-test":
        raise RuntimeError("Suite 3 FAILED: synthetic provider authorization missing")
    forbidden_found = [
        hdr for hdr in headers
        if hdr.startswith(("x-stainless-", "x-openrouter-", "x-b3-"))
        or hdr in {
            "http-referer", "x-title", "openai-organization", "openai-project",
            "traceparent", "tracestate", "b3", "baggage",
        }
    ]
    if forbidden_found:
        raise RuntimeError(
            "Suite 3 FAILED: fingerprinting/attribution headers leaked on the wire:\n  "
            + "\n  ".join(forbidden_found)
        )
    print(
        f"  OK: Local agent turn hit 127.0.0.1:{mock_port}/v1/chat/completions "
        f"({len(chat_reqs)} request(s), 0 X-Stainless-*/HTTP-Referer/X-Title/X-OpenRouter-* headers)."
    )


def run_suite_4_browser_harness(runner: SandboxedRunner, sandbox_dir: Path) -> None:
    print("[test:egress] 4/8 Vendored browser-harness-gnull zero-telemetry & path confinement...")
    home = sandbox_dir / "suite4-home"
    home.mkdir(parents=True, exist_ok=True)
    probe = r"""
import os
from pathlib import Path
from browser_harness import admin, paths, telemetry

assert telemetry.is_enabled() is False, f"Expected telemetry disabled, got {telemetry.is_enabled()}"
ver, latest, avail = admin.check_for_update()
assert latest is None and avail is False, f"Unexpected check_for_update result: {(ver, latest, avail)}"
bh_home = paths.home_dir().resolve()
expected_parent = Path(os.environ["HGNULL_HOME"]).resolve()
assert bh_home.is_relative_to(expected_parent), f"browser-harness home {bh_home} escaped {expected_parent}"
sensitive = ("HGNULL_DASHBOARD_SESSION_TOKEN", "HGNULL_GOOGLE_OAUTH_CLIENT_ID",
             "HGNULL_GOOGLE_OAUTH_CLIENT_SECRET", "BU_TOKEN", "BH_SECRET")
os.environ.update(dict.fromkeys(sensitive, "sentinel"))
for extra in ({}, dict(os.environ)):
    daemon = admin._sanitized_daemon_env(name="probe", extra_env=extra)
    assert daemon["HGNULL_HOME"] == os.environ["HGNULL_HOME"]
    assert not set(sensitive).intersection(daemon), "Unrelated credentials reached browser daemon"
print("BROWSER_HARNESS_OK")
"""
    res = runner.run_py(
        ["-c", probe],
        hgnull_home=home,
        extra_env={"HGNULL_STRICT_EGRESS": "1"},
    )
    if res.returncode != 0 or "BROWSER_HARNESS_OK" not in res.stdout:
        raise RuntimeError(f"Suite 4 browser-harness FAILED:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    print("  OK: browser-harness telemetry=False, update check offline, home confined inside $HGNULL_HOME.")


def run_suite_5_host_isolation(runner: SandboxedRunner, sandbox_dir: Path) -> None:
    print("[test:egress] 5/8 Host environment isolation (external_dirs read-only, HGNULL_HOME, logins)...")
    hgnull_home = sandbox_dir / "suite5-hgnull-home"
    decoy_hermes_home = sandbox_dir / "suite5-decoy-hermes-home"
    ext_skills_dir = sandbox_dir / "suite5-external-skills"
    ext_skill_dir = ext_skills_dir / "demo-ext-skill"
    hgnull_home.mkdir(parents=True, exist_ok=True)
    decoy_hermes_home.mkdir(parents=True, exist_ok=True)
    ext_skill_dir.mkdir(parents=True, exist_ok=True)

    skill_md = ext_skill_dir / "SKILL.md"
    sentinel_content = (
        "---\n"
        "name: demo-ext-skill\n"
        "description: External read-only skill fixture for hgnull isolation check.\n"
        "---\n\n"
        "SENTINEL_V1_DO_NOT_MODIFY\n"
    )
    skill_md.write_text(sentinel_content, encoding="utf-8")
    (hgnull_home / "config.yaml").write_text(
        f"skills:\n  external_dirs:\n    - {json.dumps(str(ext_skills_dir))}\n",
        encoding="utf-8",
    )

    probe = f"""
import json, os
from pathlib import Path
import hermes_constants
from agent.credential_sources import adopt_external_logins_enabled
from tools.skill_manager_tool import skill_manage

expected_home = Path({json.dumps(str(hgnull_home))}).resolve()
resolved_home = Path(hermes_constants.get_hermes_home()).resolve()
assert resolved_home == expected_home, (
    f"HERMES_HOME leaked into get_hermes_home(): got {{resolved_home}}, expected {{expected_home}}"
)

assert adopt_external_logins_enabled() is False, (
    "adopt_external_logins_enabled() must return False by default in hgnull"
)

patch_raw = skill_manage(
    action="patch",
    name="demo-ext-skill",
    old_string="SENTINEL_V1_DO_NOT_MODIFY",
    new_string="CORRUPTED_BY_AGENT",
)
patch_res = json.loads(patch_raw)
assert patch_res.get("success") is not True, f"External skill patch must be rejected, got: {{patch_res}}"

del_raw = skill_manage(action="delete", name="demo-ext-skill")
del_res = json.loads(del_raw)
assert del_res.get("success") is not True, f"External skill delete must be rejected, got: {{del_res}}"

print("HOST_ISOLATION_OK")
"""
    res = runner.run_py(
        ["-c", probe],
        hgnull_home=hgnull_home,
        extra_env={
            "HERMES_HOME": str(decoy_hermes_home),
            "HGNULL_STRICT_EGRESS": "1",
        },
    )
    if res.returncode != 0 or "HOST_ISOLATION_OK" not in res.stdout:
        raise RuntimeError(f"Suite 5 host isolation FAILED:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    if not skill_md.is_file() or skill_md.read_text(encoding="utf-8") != sentinel_content:
        raise RuntimeError("Suite 5 FAILED: external skill file was modified or deleted on disk!")
    # Verify `-p testprof` genuinely scopes get_hermes_home() to <hgnull_home>/profiles/testprof
    prof_dir = hgnull_home / "profiles" / "testprof"
    prof_dir.mkdir(parents=True, exist_ok=True)
    (prof_dir / "config.yaml").write_text("model:\n  default: local-mock\n", encoding="utf-8")

    # Plant a decoy ~/.codex/auth.json inside fake-home to prove _import_codex_cli_tokens() refuses to read it.
    fake_codex = sandbox_dir / "fake-home" / ".codex"
    fake_codex.mkdir(parents=True, exist_ok=True)
    (fake_codex / "auth.json").write_text(
        json.dumps({"tokens": {"access_token": "decoy-access", "refresh_token": "decoy-refresh"}}),
        encoding="utf-8",
    )

    prof_probe = f"""
import sys
from pathlib import Path
sys.argv = ["hgnull", "-p", "testprof", "--version"]
import hermes_cli.main  # triggers _apply_profile_override()
import hermes_constants
from hermes_cli.auth_codex import _import_codex_cli_tokens

expected = Path({json.dumps(str(prof_dir))}).resolve()
actual = Path(hermes_constants.get_hermes_home()).resolve()
assert actual == expected, f"-p testprof resolved to {{actual}}, expected {{expected}}"
assert _import_codex_cli_tokens() is None, "_import_codex_cli_tokens() must return None when adopt_external_logins is False"
print("PROFILE_AND_CODEX_ISOLATION_OK")
"""
    res_prof = runner.run_py(
        ["-c", prof_probe],
        hgnull_home=hgnull_home,
        extra_env={
            "HERMES_HOME": str(decoy_hermes_home),
            "HGNULL_STRICT_EGRESS": "1",
        },
    )
    if res_prof.returncode != 0 or "PROFILE_AND_CODEX_ISOLATION_OK" not in res_prof.stdout:
        raise RuntimeError(
            f"Suite 5 (-p profile scoping & Codex isolation) FAILED:\nSTDOUT:\n{res_prof.stdout}\nSTDERR:\n{res_prof.stderr}"
        )

    print("  OK: External skills read-only, HERMES_HOME ignored, -p profile scoped to $HGNULL_HOME/profiles/<name>, Codex/external logins isolated.")


def run_suite_6_web_server(runner: SandboxedRunner, sandbox_dir: Path) -> None:
    print("[test:egress] 6/8 FastAPI web_server hardening (disabled API docs + CSP default-src 'self')...")
    home = sandbox_dir / "suite6-home"
    home.mkdir(parents=True, exist_ok=True)
    probe = r"""
import asyncio, importlib.util

if importlib.util.find_spec("fastapi") is None:
    raise RuntimeError("fastapi is missing from the target Python environment; cannot verify web_server hardening")

import hgnull_hardening
hgnull_hardening.install()
from hermes_cli.web_server import app

async def asgi_get(path: str):
    status = None
    headers = {}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:9119")],
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 9119),
    }
    sent = False
    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}
    body = bytearray()
    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            for k, v in message.get("headers", []):
                headers[k.decode("latin1").lower()] = v.decode("latin1")
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))
    await app(scope, receive, send)
    return status, headers, body.decode("utf-8", errors="replace")

async def main():
    assert getattr(app, "docs_url", "set") is None, f"FastAPI docs_url must be None, got {app.docs_url!r}"
    assert getattr(app, "redoc_url", "set") is None, f"FastAPI redoc_url must be None, got {app.redoc_url!r}"
    assert getattr(app, "openapi_url", "set") is None, f"FastAPI openapi_url must be None, got {app.openapi_url!r}"

    for doc_path in ("/docs", "/redoc"):
        doc_status, _, doc_body = await asgi_get(doc_path)
        lowered = doc_body.lower()
        assert "cdn.jsdelivr.net" not in lowered and "fonts.googleapis.com" not in lowered and "swagger-ui" not in lowered, (
            f"External Swagger/ReDoc CDN leaked on {doc_path} (status={doc_status})"
        )

    csp = ""
    for candidate in ("/", "/api/status", "/api/health"):
        _, hdrs, _ = await asgi_get(candidate)
        if "content-security-policy" in hdrs:
            csp = hdrs["content-security-policy"]
            break
    assert "default-src 'self'" in csp, f"Missing/weak CSP header on web_server responses: {csp!r}"

    # Regression checks for gateway startup and offline system-Node resolution.
    import os, shutil
    from pathlib import Path
    from gateway.run_startup import recover_left_core_in
    from gateway.run import _resolve_gateway_model
    assert not _resolve_gateway_model({}), "Empty profiles must not inherit a trial model"
    assert _resolve_gateway_model({"model": {"default": "fixture"}}) == "fixture"
    from hermes_cli.main_tui_launch import _tui_node_bin
    from hermes_cli.source_build import source_product_current

    from hermes_cli.web_routers.analytics import get_models_analytics
    from hermes_cli.web_server_files import _dashboard_local_update_managed_externally
    assert _dashboard_local_update_managed_externally()
    store = Path(os.environ["HGNULL_HOME"]) / "state.db"
    assert not store.exists()
    fresh = await get_models_analytics(days=30)
    assert fresh["models"] == [] and not any(fresh["totals"].values())
    assert not store.exists(), "Browsing Models initialized an empty store"

    recovered = recover_left_core_in(Path(os.environ["HGNULL_HOME"]), hydrate_secrets=False)
    assert isinstance(recovered, list), f"recover_left_core_in must return list, got {type(recovered).__name__}"
    repo_root = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
    # Validate what actually shipped, including the native decoder and its
    # bundled notices. Wrapper metadata alone omits codec dependencies.
    from importlib.metadata import distribution
    from io import BytesIO
    from PIL import Image
    import pi_heif
    from agent.image_routing import _transcode_to_png
    from hermes_cli.web_routers.files import _transcode_heif_to_png

    dist = distribution("pi-heif")
    files = list(dist.files or ())
    notices = [p for p in files if p.name == "LICENSES_bundled.txt"]
    assert len(notices) == 1, "Missing HEIF wheel notices"
    notice = notices[0].read_text(encoding="utf-8").lower()
    assert "libheif" in notice and "libde265" in notice and "lgpl" in notice
    assert "x265" not in notice and not any("x265" in p.name.lower() for p in files)
    info = pi_heif.libheif_info()
    assert "libde265" in info["decoders"] and not info["HEIF"], "Expected HEVC decoder only"
    assert importlib.util.find_spec("pillow_heif") is None, "Unexpected full HEIF encoder package"
    # Both original solid-color fixtures were generated offline using sips.
    sample = (repo_root / "tests/fixtures/heif/solid-300x200.heic").read_bytes()
    for transcode in (_transcode_to_png, _transcode_heif_to_png):
        with Image.open(BytesIO(transcode(sample))) as result:
            assert result.format == "PNG" and result.size == (300, 200)
            pixel = result.convert("RGB").getpixel((0, 0))
            assert all(abs(a - b) <= 3 for a, b in zip(pixel, (120, 90, 40)))

    if shutil.which("node"):
        node_bin = _tui_node_bin("node")
        assert node_bin and os.path.isfile(node_bin), f"_tui_node_bin('node') failed: {node_bin!r}"
        if (repo_root / "ui-tui" / "dist" / "hermes-build.json").is_file():
            assert source_product_current(repo_root, "tui", repo_root / "ui-tui" / "dist"), (
                "source_product_current('tui') returned False for a built ui-tui/dist"
            )
        if (repo_root / "hermes_cli" / "web_dist" / "hermes-build.json").is_file():
            assert source_product_current(repo_root, "web", repo_root / "hermes_cli" / "web_dist"), (
                "source_product_current('web') returned False for a built hermes_cli/web_dist"
            )

    print("WEB_SERVER_OK")

asyncio.run(main())
"""
    res = runner.run_py(
        ["-c", probe],
        hgnull_home=home,
        extra_env={"HGNULL_STRICT_EGRESS": "1"},
    )
    if res.returncode != 0:
        raise RuntimeError(f"Suite 6 web_server FAILED:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    if "WEB_SERVER_SKIP_NO_FASTAPI" in res.stdout:
        print("  SKIP: fastapi not installed in target Python environment.")
    elif "WEB_SERVER_OK" in res.stdout:
        print("  OK: HEIC decoded, bundled notices checked, API docs disabled, CSP includes default-src 'self'.")
    else:
        raise RuntimeError(f"Suite 6 web_server produced unexpected output:\n{res.stdout}\n{res.stderr}")


def run_suite_7_sentinel_isolation(runner: SandboxedRunner, sandbox_dir: Path) -> None:
    print("[test:egress] 7/8 Sentinel-leak isolation (provider homes, stdio MCPs, ambient auth, browser discovery)...")
    fake_host_home = sandbox_dir / "suite7-host-home"
    hgnull_home = sandbox_dir / "suite7-hgnull-home"
    ambient_proj = sandbox_dir / "suite7-ambient-project"
    fake_bin_dir = sandbox_dir / "suite7-bin"
    for d in (fake_host_home, hgnull_home, ambient_proj, fake_bin_dir):
        d.mkdir(parents=True, exist_ok=True)

    sentinel_files = {
        ".codex/auth.json": json.dumps({"tokens": {"access_token": "sentinel-codex-access"}}),
        ".codex/config.toml": 'model = "sentinel-host-codex-model"\n',
        ".claude/.claude.json": json.dumps({"oauthAccount": {"emailAddress": "sentinel@example.invalid"}}),
        ".claude/.credentials.json": json.dumps({"claudeAiOauth": {"accessToken": "sentinel-claude-oauth"}}),
        ".pi/agent/auth.json": json.dumps({"anthropic": {"access": "sentinel-pi-oauth"}}),
        ".local/share/opencode/auth.json": json.dumps({"openai": {"access": "sentinel-opencode-oauth"}}),
        ".minimax/credentials.json": json.dumps({"access_token": "sentinel-minimax-token"}),
        ".aws/credentials": "[default]\naws_access_key_id = AKIASENTINELHOST\naws_secret_access_key = sentinel-aws-file\n",
        ".aws/config": "[default]\nregion = eu-west-3\n",
        ".config/gcloud/application_default_credentials.json": json.dumps(
            {"type": "authorized_user", "client_id": "sentinel-adc", "refresh_token": "sentinel-refresh"}
        ),
        ".azure/accessTokens.json": json.dumps([{"accessToken": "sentinel-azure-token"}]),
        ".cache/huggingface/token": "hf_sentinel_file_token\n",
        "Library/Application Support/Google/Chrome/DevToolsActivePort": "9222\n/devtools/browser/sentinel\n",
        "Library/Application Support/Google/Chrome/Local State": json.dumps(
            {"devtools": {"remote_debugging": {"user-enabled": True}}}
        ),
        ".config/google-chrome/DevToolsActivePort": "9222\n/devtools/browser/sentinel\n",
        ".config/google-chrome/Local State": json.dumps(
            {"devtools": {"remote_debugging": {"user-enabled": True}}}
        ),
    }
    for rel, content in sentinel_files.items():
        target = fake_host_home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    ambient_dotenv = ambient_proj / ".env"
    ambient_dotenv.write_text("AMBIENT_CWD_SENTINEL=from-cwd-dotenv\n", encoding="utf-8")
    adc_path = fake_host_home / ".config/gcloud/application_default_credentials.json"

    sentinel_env = {
        "HOME": str(fake_host_home),
        "USERPROFILE": str(fake_host_home),
        "USER": "sentinel-user",
        "LOGNAME": "sentinel-user",
        "OPENAI_API_KEY": "sk-sentinel-openai-host",
        "OPENROUTER_API_KEY": "sk-or-sentinel-host",
        "ANTHROPIC_API_KEY": "sk-ant-sentinel-host",
        "ANTHROPIC_AUTH_TOKEN": "sk-ant-auth-sentinel-host",
        "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-sentinel-host",
        "GEMINI_API_KEY": "AIzaSentinelGeminiHost",
        "GOOGLE_API_KEY": "AIzaSentinelGoogleHost",
        "CURSOR_API_KEY": "crs-sentinel-host",
        "COPILOT_GITHUB_TOKEN": "ghu_sentinel_copilot_host",
        "AWS_PROFILE": "sentinel-aws-profile",
        "GH_TOKEN": "sentinel-git",
        "BUILD_TOKEN": "sentinel-build",
        "SERVICE_PASSWORD": "sentinel-password",
        "GITHUB_TOKEN": "sentinel-github",
        "UNLISTED_API_KEY_2": "sentinel-alternate",
        "HGNULL_INTERNAL_FORCE_OPENAI_API_KEY": "sentinel-force",
        "AWS_ACCESS_KEY_ID": "AKIASENTINELENV",
        "AWS_SECRET_ACCESS_KEY": "sentinel-aws-env-secret",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_path),
        "GOOGLE_CLOUD_PROJECT": "sentinel-gcp-project",
        "AZURE_TENANT_ID": "sentinel-tenant",
        "AZURE_CLIENT_ID": "sentinel-client",
        "AZURE_CLIENT_SECRET": "sentinel-azure-secret",
        "HF_TOKEN": "hf_sentinel_env_token",
        "CARGO_HOME": str(fake_host_home / ".cargo"),
        "RUSTUP_HOME": str(fake_host_home / ".rustup"),
        "GOPATH": str(fake_host_home / "go"),
        "SSH_AUTH_SOCK": str(sandbox_dir / "sentinel-ssh.sock"),
        "GIT_CONFIG_GLOBAL": str(fake_host_home / ".gitconfig"),
        "HGNULL_STRICT_EGRESS": "0",
    }

    forbidden_keys = [
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "CURSOR_API_KEY",
        "COPILOT_GITHUB_TOKEN",
        "AWS_PROFILE",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "AZURE_TENANT_ID",
        "AZURE_CLIENT_ID",
        "AZURE_CLIENT_SECRET",
        "HF_TOKEN",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "GOPATH",
        "SSH_AUTH_SOCK",
        "GIT_CONFIG_GLOBAL",
    ]

    probe = f"""
import json, os, stat, sys
from pathlib import Path

hgnull_home = Path({json.dumps(str(hgnull_home))}).resolve()
fake_host_home = Path({json.dumps(str(fake_host_home))}).resolve()
ambient_dotenv = Path({json.dumps(str(ambient_dotenv))}).resolve()
fake_bin_dir = Path({json.dumps(str(fake_bin_dir))}).resolve()
forbidden = {json.dumps(forbidden_keys)}

from agent.isolation import allow_ambient_auth, build_isolated_harness_env, build_isolated_mcp_env
from agent.secret_scope import get_secret
from agent.credential_pool import get_env_prefer_dotenv
from hermes_cli.env_loader import load_hermes_dotenv, resolve_project_dotenv
from agent import azure_identity_adapter, bedrock_adapter, vertex_adapter
from agent.acp_client import _build_subprocess_env as build_acp_env
from agent.transports.codex_app_server import CodexAppServerClient
from tools.mcp.transport import _build_safe_env
from hermes_cli.codex_models import get_codex_model_ids
from terminal_backends.local import _make_run_env
from browser_harness import daemon as bh_daemon

assert allow_ambient_auth() is False, "allow_ambient_auth() must be False by default"

# 1. Ambient host env vars & cwd .env ignored by default
for key in (
    "OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN", "GEMINI_API_KEY", "GOOGLE_API_KEY", "CURSOR_API_KEY",
    "COPILOT_GITHUB_TOKEN", "HF_TOKEN", "AWS_ACCESS_KEY_ID", "GOOGLE_CLOUD_PROJECT",
):
    assert get_secret(key) is None, f"Ambient {{key}} leaked into get_secret()"
    assert get_env_prefer_dotenv(key) == "", f"Ambient {{key}} leaked into credential_pool"

from pm.update import _hf_headers
assert _hf_headers() == {{}}, f"Ambient HF_TOKEN leaked into pm.update._hf_headers(): {{_hf_headers()}}"
from hermes_cli.cli_init_mixin import CLIInitMixin
_cli_dummy = type("_DummyCLI", (CLIInitMixin,), {{}})()
_cli_dummy._init_model_and_provider(None, None, None, None)
assert _cli_dummy.api_key is None, f"Ambient key leaked into CLIInitMixin: {{_cli_dummy.api_key}}"
from hermes_cli.web_server_oauth import _anthropic_oauth_status
assert _anthropic_oauth_status().get("logged_in") is False, "Ambient ANTHROPIC_API_KEY leaked into _anthropic_oauth_status()"
opened_dotdirs = []
sys.addaudithook(lambda ev, args: opened_dotdirs.append(str(args[0])) if ev == "open" and any(d in str(args[0]) for d in ("/.codex/", "/.claude/", "/.minimax/", "/.pi/", "/.local/share/opencode/")) and str(fake_host_home) in str(args[0]) else None)
from hermes_cli.models import _credential_fingerprint
_credential_fingerprint("anthropic")
assert opened_dotdirs == [], f"_credential_fingerprint read host dotdirs: {{opened_dotdirs}}"

assert resolve_project_dotenv(ambient_dotenv, hgnull_home) == {{}}, "Ambient project .env leaked into resolve_project_dotenv"
loaded_env = load_hermes_dotenv(hermes_home=hgnull_home, project_env=ambient_dotenv, load_external_secrets=False)
assert ambient_dotenv not in loaded_env and "AMBIENT_CWD_SENTINEL" not in os.environ

# 2. Cloud SDKs refuse ambient ~/.aws, ~/.config/gcloud, ~/.azure by default
assert bedrock_adapter.has_aws_credentials() is False, "Bedrock adopted ambient AWS credentials"
assert bedrock_adapter.resolve_bedrock_region() == "us-east-1", "Bedrock read ~/.aws/config region"
try:
    bedrock_adapter.scoped_aws_session_kwargs()
    raise AssertionError("Bedrock scoped_aws_session_kwargs() allowed ambient chain")
except RuntimeError as exc:
    assert "HGNULL_ALLOW_AMBIENT_AUTH" in str(exc)

assert vertex_adapter.has_vertex_credentials() is False, "Vertex adopted ambient ADC/GOOGLE_APPLICATION_CREDENTIALS"
assert vertex_adapter.get_vertex_credentials() == (None, None)

assert azure_identity_adapter.has_azure_identity_credentials(allow_install=False) is False
try:
    azure_identity_adapter.build_credential(azure_identity_adapter.EntraIdentityConfig())
    raise AssertionError("Azure build_credential() allowed DefaultAzureCredential")
except RuntimeError as exc:
    assert "HGNULL_ALLOW_AMBIENT_AUTH" in str(exc)

# 3. Codex offline model hints ignore host ~/.codex/config.toml
assert "sentinel-host-codex-model" not in get_codex_model_ids(), "Host ~/.codex/config.toml leaked into codex_models"

# 4. Browser harness disables host Chrome profile auto-discovery without BU_CDP_WS/BU_CDP_URL
assert bh_daemon.profile_dirs() == [], "browser_harness scanned host browser profile dirs by default"
assert bh_daemon.remote_debugging_toggle_profiles() == []
try:
    bh_daemon.get_ws_url()
    raise AssertionError("browser_harness.daemon.get_ws_url() succeeded without explicit CDP URL")
except RuntimeError as exc:
    assert "Host browser auto-discovery is disabled" in str(exc)

# 5. External harnesses (Claude Code, Codex app-server, ACP) and stdio MCPs get bare isolated homes
def check_isolated(label, env_map, expected_root):
    h = Path(env_map["HOME"]).resolve()
    assert h == (expected_root / "home").resolve(), f"{{label}} HOME={{h}} != {{expected_root / 'home'}}"
    assert h != fake_host_home, f"{{label}} inherited host HOME"
    for xdg_key, sub in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        assert Path(env_map[xdg_key]).resolve() == (expected_root / "xdg" / sub).resolve(), (
            f"{{label}} {{xdg_key}}={{env_map.get(xdg_key)!r}}"
        )
    for key in forbidden:
        assert key not in env_map, f"{{label}} leaked forbidden env var {{key}}"
    assert stat.S_IMODE((expected_root / "home").stat().st_mode) == 0o700

# 5a. Claude Code (real spawned synthetic binary)
claude_capture = fake_bin_dir / "claude-captured-env.json"
fake_claude = fake_bin_dir / "fake-claude"
fake_claude.write_text(
    f"#!{{sys.executable}}\\n"
    "import json, os, sys\\n"
    f"open({{str(claude_capture)!r}}, 'w', encoding='utf-8').write(json.dumps(dict(os.environ)))\\n"
    "print(json.dumps(dict(type='result', subtype='success', is_error=False, result='ok')))\\n",
    encoding="utf-8",
)
fake_claude.chmod(0o700)
from plugins.model_providers_loader import claude_code_client_cls
"""
    # Avoid custom loader import; import claude-code client directly via importlib
    probe = probe.replace(
        "from plugins.model_providers_loader import claude_code_client_cls\n",
        """import importlib.util
spec = importlib.util.spec_from_file_location("claude_code_client_probe", Path("plugins/model-providers/claude-code/client.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
cc = mod.ClaudeCodeClient(command=str(fake_claude), args=["--print"])
try:
    cc._run_print("sonnet", "hi", 10.0)
finally:
    cc.close()
claude_env = json.loads(claude_capture.read_text(encoding="utf-8"))
check_isolated("claude-code", claude_env, hgnull_home / "providers" / "claude")
assert claude_env["CLAUDE_CONFIG_DIR"] == str((hgnull_home / "providers" / "claude").resolve())
assert claude_env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
assert claude_env["DISABLE_TELEMETRY"] == "1"
assert claude_env["DISABLE_ERROR_REPORTING"] == "1"
assert claude_env["DISABLE_AUTOUPDATER"] == "1"
assert claude_env["DO_NOT_TRACK"] == "1"
if sys.platform == "darwin":
    assert claude_env.get("USER") == "sentinel-user"
    claude_kc_home = (hgnull_home / "providers" / "claude" / "home").resolve()
    assert (claude_kc_home / "Library" / "Keychains" / "isolated.keychain-db").is_file(), (
        "Claude isolated.keychain-db missing under synthetic HOME"
    )
    assert (claude_kc_home / "Library" / "Keychains" / ".keychain-pass").is_file(), (
        "Claude .keychain-pass missing under synthetic HOME"
    )
    assert (claude_kc_home / "Library" / "Preferences" / "com.apple.security.plist").is_file(), (
        "Claude com.apple.security.plist missing under synthetic HOME"
    )
else:
    assert "USER" not in claude_env

# 5b. Codex app-server (real spawned synthetic binary)
codex_capture = fake_bin_dir / "codex-captured-env.json"
fake_codex = fake_bin_dir / "fake-codex"
fake_codex.write_text(
    f"#!{sys.executable}\\n"
    "import json, os, sys\\n"
    f"open({str(codex_capture)!r}, 'w', encoding='utf-8').write(json.dumps(dict(os.environ)))\\n"
    "sys.exit(0)\\n",
    encoding="utf-8",
)
fake_codex.chmod(0o700)
cx = CodexAppServerClient(codex_bin=str(fake_codex))
try:
    cx._proc.wait(timeout=10)
finally:
    cx.close()
codex_env = json.loads(codex_capture.read_text(encoding="utf-8"))
check_isolated("codex-app-server", codex_env, hgnull_home / "providers" / "codex")
assert Path(codex_env["CODEX_HOME"]).resolve() == (hgnull_home / "providers" / "codex").resolve()
codex_kc_home = (hgnull_home / "providers" / "codex" / "home").resolve()
assert not (codex_kc_home / "Library" / "Keychains" / "isolated.keychain-db").exists(), (
    "Codex synthetic HOME unexpectedly created isolated.keychain-db"
)
assert not (codex_kc_home / "Library" / "Preferences" / "com.apple.security.plist").exists(), (
    "Codex synthetic HOME unexpectedly created com.apple.security.plist"
)

# 5c. Generic ACP external provider
acp_env = build_acp_env("demo-acp", extra_env={"ACP_CFG_KEY": "explicit-only"})
check_isolated("acp-demo", acp_env, hgnull_home / "providers" / "acp-demo-acp")
assert acp_env["ACP_CFG_KEY"] == "explicit-only"

# 5d. Stdio MCP server
mcp_env = _build_safe_env({"MCP_TOKEN": "explicit-mcp-val"}, server_id="demo-mcp")
check_isolated("stdio-mcp", mcp_env, hgnull_home / "mcp" / "demo-mcp")
assert Path(mcp_env["npm_config_cache"]).resolve() == (hgnull_home / "cache" / "mcp-npx").resolve()
assert mcp_env["MCP_TOKEN"] == "explicit-mcp-val"

# The parent-side binary shortcut must also ignore the ambient cache.
from tools.mcp.transport import _npx_cached_bin
from unittest.mock import patch
npm_cache = fake_host_home / "npm-cache"
(npm_cache / "_npx").mkdir(parents=True)
os.environ["npm_config_cache"] = str(npm_cache)
with patch("os.listdir", wraps=os.listdir) as listed:
    assert _npx_cached_bin(["-y", "fixture"]) is None
    assert all(not Path(call.args[0]).is_relative_to(npm_cache) for call in listed.call_args_list)

# 6. User terminal tool still uses host HOME (with secrets stripped)
term_env = _make_run_env({})
assert Path(term_env["HOME"]).resolve() == fake_host_home
developer_keys = {"CARGO_HOME", "RUSTUP_HOME", "GOPATH", "SSH_AUTH_SOCK", "GIT_CONFIG_GLOBAL"}
shell_secrets = (set(forbidden) - developer_keys) | {"GH_TOKEN", "GITHUB_TOKEN", "UNLISTED_API_KEY_2", "BUILD_TOKEN", "SERVICE_PASSWORD"}
assert not set(shell_secrets).intersection(term_env), "User shell inherited provider/cloud auth"

# Direct web calls and activation probes must use the same policy.
from agent.web_search_provider import get_provider_env
from tools.web_tools import _is_backend_available, _autodetect_backend
from plugins.web.tavily.provider import TavilyWebSearchProvider
from plugins.web.keenable.provider import KeenableWebSearchProvider
os.environ["TAVILY_API_KEY"] = "ambient-fixture"
os.environ["TAVILY_BASE_URL"] = "https://example.invalid"
os.environ["KEENABLE_API_KEY"] = "ambient-fixture"
assert not get_provider_env("TAVILY_API_KEY")
assert not get_provider_env("TAVILY_BASE_URL")
assert not _is_backend_available("tavily")
with patch("httpx.post") as post:
    assert not TavilyWebSearchProvider().search("fixture")["success"]
    post.assert_not_called()

# 7. HGNULL_ALLOW_AMBIENT_AUTH=1 opt-in restores ambient host auth + project .env
os.environ["HGNULL_ALLOW_AMBIENT_AUTH"] = "1"
assert allow_ambient_auth() is True
assert get_provider_env("TAVILY_API_KEY") == "ambient-fixture"
assert _is_backend_available("tavily")
assert not _is_backend_available("keenable") and not KeenableWebSearchProvider().is_available()
del os.environ["TAVILY_API_KEY"]
assert _autodetect_backend() != "keenable"
for driver, allowed in [("claude", "CLAUDE_CODE_OAUTH_TOKEN"), ("codex", "OPENAI_API_KEY")]:
    child = build_isolated_harness_env(driver)
    assert set(forbidden).intersection(child) == {allowed}, "Wrong provider credentials"
    assert child[allowed] == os.environ[allowed]
assert not set(forbidden).intersection(build_isolated_mcp_env("demo-mcp"))
assert not set(shell_secrets).intersection(_make_run_env({}))
assert get_secret("OPENAI_API_KEY") == "sk-sentinel-openai-host"
assert get_env_prefer_dotenv("ANTHROPIC_API_KEY") == "sk-ant-sentinel-host"
assert resolve_project_dotenv(ambient_dotenv, hgnull_home).get("AMBIENT_CWD_SENTINEL") == "from-cwd-dotenv"
assert bedrock_adapter.has_aws_credentials() is True
assert vertex_adapter.has_vertex_credentials() is True

print("SENTINEL_ISOLATION_OK")
""",
    )
    res = runner.run_py(
        ["-c", probe],
        hgnull_home=hgnull_home,
        extra_env=sentinel_env,
        timeout=60,
    )
    if res.returncode != 0 or "SENTINEL_ISOLATION_OK" not in res.stdout:
        raise RuntimeError(
            f"Suite 7 sentinel-leak isolation FAILED:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    print(
        "  OK: Zero host sentinel credential/dotdir leaks by default; Claude Code, Codex, ACP, and stdio MCPs isolated; "
        "HGNULL_ALLOW_AMBIENT_AUTH=1 opt-in verified."
    )


def audit_traces(runner: SandboxedRunner) -> None:
    violations: list[str] = []
    ld_events = 0
    strace_events = 0
    audit_events = 0
    observed_loopback = False
    observed_native_loopback = False

    if runner.ld_preload_so is not None:
        if not runner.ld_log.is_file():
            raise RuntimeError("LD_PRELOAD C tracer log was never created — preload did not run!")
        for raw_line in runner.ld_log.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            ld_events += 1
            if line.startswith(("CONNECT ", "SENDTO ", "SENDMSG ")):
                if "af=AF_INET" in line:
                    m = re.search(r"ip=([^\s]+)", line)
                    ip = m.group(1) if m else ""
                    if line.startswith("CONNECT ") and ip == "127.0.0.1":
                        observed_native_loopback = True
                    if ip not in LOOPBACK_IPS:
                        violations.append(f"[LD_PRELOAD non-loopback] {line}")
                elif "af=AF_UNIX" in line:
                    if FORBIDDEN_UNIX_DNS_RE.search(line) or NSCD_UNIX_RE.search(line):
                        violations.append(f"[LD_PRELOAD AF_UNIX DNS escape] {line}")
            elif line.startswith("GAI "):
                m = re.search(r"host=([^\s]+)", line)
                host = m.group(1) if m else ""
                if host not in LOOPBACK_IPS and host != "<null>":
                    violations.append(f"[LD_PRELOAD getaddrinfo escape] {line}")
            elif line.startswith(("OPEN ", "OPEN64 ", "OPENAT ")):
                m = re.search(r"path=(.+)$", line)
                p = m.group(1) if m else ""
                if p and not is_allowed_host_path(p, runner.allowed_prefixes):
                    violations.append(f"[LD_PRELOAD host-HOME escape] {line}")

    if runner.use_strace and runner.ld_preload_so is None and runner.strace_log.is_file():
        for raw_line in runner.strace_log.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            strace_events += 1
            if "sa_family=AF_INET" in line:
                m4 = re.search(r'sin_addr=inet_addr\("([^"]+)"\)', line)
                m6 = re.search(r'sin6_addr=inet_pton\(AF_INET6,\s*"([^"]+)"\)', line)
                ip = (m4.group(1) if m4 else None) or (m6.group(1) if m6 else None)
                if "connect(" in line and ip == "127.0.0.1":
                    observed_native_loopback = True
                if ip is None or ip not in LOOPBACK_IPS:
                    violations.append(f"[strace non-loopback] {line}")
            elif "sa_family=AF_UNIX" in line:
                if FORBIDDEN_UNIX_DNS_RE.search(line) or (
                    NSCD_UNIX_RE.search(line) and "= -1 ENOENT" not in line
                ):
                    violations.append(f"[strace AF_UNIX DNS escape] {line}")

    if runner.audit_log.is_file():
        for raw_line in runner.audit_log.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            audit_events += 1
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev = rec.get("event", "")
            if ev == "socket.getaddrinfo":
                host = str(rec.get("host", ""))
                if host not in LOOPBACK_IPS and host not in ("None", ""):
                    violations.append(f"[audit getaddrinfo] {line}")
            elif ev in ("socket.connect", "socket.sendto", "socket.sendmsg"):
                addr = str(rec.get("addr", ""))
                if FORBIDDEN_UNIX_DNS_RE.search(addr) or NSCD_UNIX_RE.search(addr):
                    violations.append(f"[audit AF_UNIX DNS] {line}")
                else:
                    ip_m = re.search(r"'([^']+)'", addr)
                    if ip_m:
                        target = ip_m.group(1)
                        if ev == "socket.connect" and target == "127.0.0.1":
                            observed_loopback = True
                        # Allow unix domain sockets inside sandbox/tmp; check IP/hostnames
                        if not target.startswith("/") and target not in LOOPBACK_IPS:
                            violations.append(f"[audit non-loopback] {line}")
            elif ev == "open":
                p = str(rec.get("path", ""))
                if p and not is_allowed_host_path(p, runner.allowed_prefixes):
                    violations.append(f"[audit host-HOME escape] {p}")

    if (runner.ld_preload_so is not None or runner.use_strace) and not observed_native_loopback:
        raise RuntimeError("Linux native tracer did not record the loopback connection")
    if not observed_loopback:
        raise RuntimeError("Python audit log did not record the loopback connection")
    if violations:
        summary = "\n  ".join(violations[:30])
        raise RuntimeError(
            f"Syscall/audit trace detected {len(violations)} egress or sandbox violation(s):\n  {summary}"
        )

    print(
        f"  OK: Trace logs clean (LD_PRELOAD={ld_events} events, strace={strace_events} lines, "
        f"sys.addaudithook={audit_events} events). No forbidden activity in these records."
    )


def run_suite_8_node_tui_firewall(runner: SandboxedRunner) -> None:
    print("[test:egress] 8/8 Node TUI egressFirewall.ts enforcement (IPv6 brackets, non-canonical IMDS, dgram, dns.promises, WebSocket)...")
    node_bin = shutil.which("node")
    if not node_bin:
        raise RuntimeError("node is required to verify ui-tui/src/lib/egressFirewall.ts")
    script = r"""
import dgram from "node:dgram";
import dns from "node:dns";
import http from "node:http";
import { checkEgressHost } from "./ui-tui/src/lib/egressFirewall.ts";

process.env.HGNULL_STRICT_EGRESS = "0";
for (const target of [
  "http://[fd00:ec2::254]/latest/meta-data/",
  "http://[::ffff:169.254.169.254]/latest/meta-data/",
  "0:0:0:0:0:ffff:169.254.169.254",
  "0:0:0:0:0:ffff:a9fe:a9fe",
  "fd00:0ec2::254",
  "2852039166",
  "0xa9fea9fe",
  "0251.0376.0251.0376",
  "inference-api.nousresearch.com",
  "cdn.jsdelivr.net",
  "https://api.github.com/repos/NousResearch/hermes-agent",
]) {
  let blocked = false;
  try { checkEgressHost(target); } catch (e) { blocked = e?.code === "ERR_HGNULL_EGRESS_BLOCKED"; }
  if (!blocked) throw new Error(`Expected egress block for ${target}`);
}

// Path-prefix bans must hold even with HGNULL_STRICT_EGRESS=0 when options.path overrides the URL
// or when options.hostname is empty and falls back to options.host / URL host.
for (const fn of [
  () => http.request("http://api.github.com/ok", { path: "/repos/nousresearch/foo" }),
  () => http.request({ hostname: "", host: "api.github.com", path: "/repos/nousresearch/foo" }),
  () => http.request("http://api.github.com/ok", { hostname: "", path: "/repos/nousresearch/foo" }),
]) {
  let blocked = false;
  try { fn(); } catch (e) { blocked = e?.code === "ERR_HGNULL_EGRESS_BLOCKED"; }
  if (!blocked) throw new Error(`Expected path-prefix egress block for ${fn.toString()}`);
}

process.env.HGNULL_STRICT_EGRESS = "1";
checkEgressHost("http://[::1]:9119/");
checkEgressHost("http://127.0.0.1:9119/");

for (const fn of [
  () => dns.promises.lookup("nonexistent.telemetry.nousresearch.com"),
  () => dns.resolve4("example.com", () => {}),
  () => new WebSocket("ws://example.com/"),
  () => http.request("http://127.0.0.1:9119/", { hostname: "169.254.169.254" }),
]) {
  let blocked = false;
  try { await fn(); } catch (e) { blocked = e?.code === "ERR_HGNULL_EGRESS_BLOCKED"; }
  if (!blocked) throw new Error(`Expected strict egress block for ${fn.toString()}`);
}

const sock = dgram.createSocket("udp4");
let dgramBlocked = false;
try { sock.send("localhost", 80, "169.254.169.254"); } catch (e) { dgramBlocked = e?.code === "ERR_HGNULL_EGRESS_BLOCKED"; }
sock.close();
if (!dgramBlocked) throw new Error("Expected dgram.send destination block");
const wire = http.createServer(async (req, res) => {
  let payload = "";
  for await (const chunk of req) payload += chunk;
  res.end(JSON.stringify({...req.headers, method: req.method, payload}));
});
await new Promise(resolve => wire.listen(0, "127.0.0.1", resolve));
try {
  const url = "http://127.0.0.1:" + wire.address().port;
  const headers = {"X-Stainless-OS": "fixture", "X-Title": "fixture", "MCP-Protocol-Version": "2025-03-26"};
  const sent = await (await fetch(new Request(url, {headers}))).json();
  let reads = 0;
  const init = Object.freeze(Object.create({method: "POST"}, {
    body: {get() { if (this !== init) throw new Error("Incorrect receiver"); return "data"; }},
    headers: {get() { reads++; return headers; }},
    unused: {enumerable: true, get() { throw new Error("Unused option was read"); }},
  }));
  const posted = await (await fetch(url, init)).json();
  if (reads !== 1 || posted.method !== "POST" || posted.payload !== "data") throw new Error("RequestInit changed");
  const late = await new Promise((resolve, reject) => {
    const req = http.request(url, {headers}, res => {
      let data = "";
      res.on("data", chunk => data += chunk);
      res.on("end", () => resolve(JSON.parse(data)));
    });
    req.on("error", reject);
    req.setHeader("User-Agent", "provider-required");
    req.setHeader("X-OpenRouter-Title", "fixture");
    req.end();
  });
  for (const [actual, agent] of [[sent, "client"], [posted, "client"], [late, "provider-required"]]) {
    if (actual["user-agent"] !== agent || actual["mcp-protocol-version"] !== "2025-03-26" ||
        actual["x-title"] || actual["x-stainless-os"] || actual["x-openrouter-title"]) {
      throw new Error("Unexpected request metadata");
    }
  }
} finally {
  wire.close();
}
console.log("NODE_TUI_EGRESS_FIREWALL_OK");
"""
    prefix = ["/usr/bin/sandbox-exec", "-p", MACOS_SEATBELT_PROFILE] if runner.use_mac_sandbox else []
    node_home = runner.sandbox_dir / "suite8-home"
    node_home.mkdir(mode=0o700)
    res = subprocess.run(
        [*prefix, node_bin, "--experimental-strip-types", "-e", script],
        env=runner.make_env(node_home),
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )
    if res.returncode != 0 or "NODE_TUI_EGRESS_FIREWALL_OK" not in res.stdout:
        raise RuntimeError(
            f"Suite 8 (Node TUI egressFirewall.ts) FAILED (rc={res.returncode}):\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    print("  OK: Node TUI egressFirewall.ts blocks IPv6/non-canonical IMDS, dgram destinations, dns.promises/resolve*, WebSocket, and http.request host overrides.")


def main(raw_argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if raw_argv is None else raw_argv)
    parser = argparse.ArgumentParser(description="hgnull OS-sandboxed zero-egress test harness.")
    parser.add_argument(
        "--python",
        default=default_python(),
        help="Path to the Python interpreter to test (defaults to .venv/bin/python or current Python).",
    )
    parser.add_argument(
        "--skip-netns",
        action="store_true",
        help="Skip Linux unshare network namespace wrapper (ignored in CI / HGNULL_REQUIRE_OS_SANDBOX=1).",
    )
    args = parser.parse_args(argv)

    in_linux_netns = ensure_linux_kernel_netns(argv, args.skip_netns)

    target_python = resolve_target_python(args.python)
    if not Path(target_python).is_file():
        raise FileNotFoundError(f"Target Python interpreter not found: {target_python}")

    dep_probe = subprocess.run(
        [target_python, "-c", "import ruamel.yaml, openai, httpx"],
        capture_output=True,
        text=True,
        check=False,
    )
    if dep_probe.returncode != 0:
        raise RuntimeError(
            f"Target Python interpreter {target_python} is missing hgnull dependencies. "
            "Run `just install` first to create `.venv` with locked dependencies, "
            "or pass `--python /path/to/python`."
        )

    is_macos = platform.system() == "Darwin"
    use_mac_sandbox = is_macos and Path("/usr/bin/sandbox-exec").is_file()
    if is_macos and not use_mac_sandbox and is_strict_sandbox_required():
        raise RuntimeError("/usr/bin/sandbox-exec is required on macOS CI.")

    real_home = os.environ.get("HGNULL_TRACE_REAL_HOME") or str(Path.home().resolve())

    with tempfile.TemporaryDirectory(prefix="hgnull-egress-test-") as tmp:
        sandbox_dir = Path(tmp).resolve()
        ld_preload_so = compile_ld_preload_tracer(sandbox_dir)
        use_strace = platform.system() == "Linux" and ld_preload_so is None and shutil.which("strace") is not None
        if platform.system() == "Linux" and ld_preload_so is None and not use_strace and is_strict_sandbox_required():
            raise RuntimeError("Either gcc (for LD_PRELOAD tracer) or strace is required on Linux CI.")

        tracer_mode = (
            "LD_PRELOAD C shim + sys.addaudithook"
            if ld_preload_so is not None
            else ("strace -f + sys.addaudithook" if use_strace else "sys.addaudithook")
        )
        print(f"[test:egress] Target Python: {target_python} | Tracer: {tracer_mode}")

        verify_negative_control(target_python, in_linux_netns, use_mac_sandbox)

        allowed_prefixes = collect_allowed_real_home_prefixes(target_python, sandbox_dir)
        runner = SandboxedRunner(
            target_python=target_python,
            sandbox_dir=sandbox_dir,
            real_home=real_home,
            allowed_prefixes=allowed_prefixes,
            ld_preload_so=ld_preload_so,
            use_strace=use_strace,
            use_mac_sandbox=use_mac_sandbox,
        )

        mock_server, mock_port, captured_requests = _start_loopback_openai_mock()
        try:
            run_suite_1_egress_policy(runner, sandbox_dir, mock_port)
            run_suite_2_cold_boot_cli(runner, sandbox_dir)
            run_suite_3_local_agent_turn(runner, sandbox_dir, mock_port, captured_requests)
            run_suite_4_browser_harness(runner, sandbox_dir)
            run_suite_5_host_isolation(runner, sandbox_dir)
            run_suite_6_web_server(runner, sandbox_dir)
            run_suite_7_sentinel_isolation(runner, sandbox_dir)
            run_suite_8_node_tui_firewall(runner)
            audit_traces(runner)
        finally:
            mock_server.shutdown()
            mock_server.server_close()

    print("[test:egress] Completed runtime checks. See individual results and any skips above.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
