"""``hgnull debug`` debug tools for hgnull."""

import contextlib
import datetime
import gzip
import io
import json
import logging
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

from hermes_cli.output_privacy import display_endpoint
from utils.safe_diagnostics import safe_detail
from hermes_constants import get_hermes_home
from hermes_cli.debug_redaction import redact_debug_support_text
from utils import atomic_json_write

logger = logging.getLogger(__name__)

# Prepended to upload-bound content when redaction is enabled so paste reviewers know.
_REDACTION_BANNER = (
    "[hgnull debug share: log content redacted at upload time. "
    "run with --no-redact to disable]\n")
_PASTE_RS_URL = ""
_DPASTE_COM_URL = ""
_USER_AGENT = "hgnull/debug"
_MAX_LOG_BYTES = 512_000
_AUTO_DELETE_SECONDS = 21600  # 6 hours

# Pending-deletion tracking: the gateway cron ticker calls ``_sweep_expired_pastes`` hourly and
# ``hermes debug`` sweeps on entry (CLI-only users). Replaced a fork-and-sleep subprocess that
# leaked ~20 MB per share.


_PENDING_LOCK_HOLDER = threading.local()


def _pending_file() -> Path:
    return get_hermes_home() / "pastes" / "pending.json"


def _load_pending() -> list[dict]:
    try:
        data = json.loads(_pending_file().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [e for e in data if isinstance(e, dict) and {"url", "expire_at"} <= e.keys()]


def _save_pending(entries: list[dict]) -> None:
    try:
        atomic_json_write(_pending_file(), entries)
    except OSError:
        pass  # non-fatal — worst case the user runs ``hermes debug delete`` manually


@contextlib.contextmanager
def _pending_lock():
    """Cross-process lock for pending.json read-modify-write (gateway sweep vs CLI/gateway share)."""
    from hermes_cli.auth import _file_lock
    path = _pending_file()
    with _file_lock(path.with_name(path.name + ".lock"), _PENDING_LOCK_HOLDER, 10.0,
                    f"Timed out waiting for the pending paste list lock ({path})"):
        yield


def _sweep_expired_pastes(now: Optional[float] = None) -> tuple[int, int]:
    """Disabled in hgnull: external paste uploads and deletes are disabled."""
    return (0, 0)


def _keep_after_sweep(entry: dict, reaped: set[str], current: float) -> bool:
    try:
        expire_at = float(entry.get("expire_at", 0))
    except (TypeError, ValueError):
        return False
    # A URL re-scheduled during the sweep has a future expiry and must stay.
    return not (entry.get("url", "") in reaped and expire_at <= current)


def _best_effort_sweep_expired_pastes() -> None:
    """Pending-paste cleanup that never lets /debug fail offline."""
    with contextlib.suppress(Exception):
        _sweep_expired_pastes()


_PRIVACY_NOTICE = """\
External paste uploads are disabled in hgnull.
Use --local to view the debug summary on this machine without uploading.
"""

_GATEWAY_PRIVACY_NOTICE = (
    "External paste uploads are disabled in hgnull. Use `/debug local` to view locally.")


def _extract_paste_id(url: str) -> Optional[str]:
    return None


def _is_dpaste_url(url: str) -> bool:
    return False


def delete_paste(url: str) -> bool:
    raise ValueError("External paste deletion is disabled in hgnull.")


def _schedule_auto_delete(urls: list[str], delay_seconds: int = _AUTO_DELETE_SECONDS):
    return None


def _post_paste(service: str, endpoint: str, body: bytes, content_type: str) -> str:
    raise RuntimeError("External paste uploads are disabled in hgnull.")


def _upload_paste_rs(content: str) -> str:
    raise RuntimeError("External paste uploads are disabled in hgnull.")


def _upload_dpaste_com(content: str, expiry_days: int = 1) -> str:
    raise RuntimeError("External paste uploads are disabled in hgnull.")


def upload_to_pastebin(content: str, expiry_days: int = 1) -> str:
    raise RuntimeError("External paste uploads are disabled in hgnull. Run with --local instead.")


@dataclass
class LogSnapshot:
    """Single-read snapshot of a log file used by debug-share."""
    path: Optional[Path]
    tail_text: str
    full_text: Optional[str]


def _primary_log_path(log_name: str) -> Optional[Path]:
    """Where *log_name* would live if present. Doesn't check existence."""
    from hermes_cli.logs import log_file_path
    return log_file_path(log_name)  # update/handoff: the ROOT home's, whatever profile is active


# Logs written by a client process, invisible to a remote/docker/SSH backend running `debug
# share`; a bare "(file not found)" would read as "the app logged nothing" and misdirect triage.
_CLIENT_SIDE_LOGS = {
    "desktop": (
        "written by hgnull on the machine running the app, not by this "
        "backend. If the desktop connects to a remote/docker/SSH backend, collect "
        "it on that client machine")}


def _missing_log_note(log_name: str) -> str:
    """Explain a missing log instead of stating a bare absence."""
    reason = _CLIENT_SIDE_LOGS.get(log_name)
    if reason is None:
        return "(file not found)"
    primary = _primary_log_path(log_name)
    return f"(not on this host: {reason}{f' — expected at {primary}' if primary else ''})"


def _resolve_log_path(log_name: str) -> Optional[Path]:
    """First non-empty candidate for *log_name* (primary, then the .1 rotation), or None."""
    primary = _primary_log_path(log_name)
    if primary is None:
        return None
    for candidate in (primary, primary.parent / f"{primary.name}.1"):
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate
    return None


def _read_tail_bytes(
    log_path: Path, size: int, max_bytes: int, tail_lines: int
) -> tuple[bytes, int, bool]:
    """Return a bounded tail, its file offset, and whether it starts on a line boundary."""
    with open(log_path, "rb") as f:
        if size <= max_bytes:
            return f.read(), 0, True
        chunk_size = 8192
        pos = size
        chunks: list[bytes] = []
        total = 0
        newline_count = 0
        while (pos > 0 and total < max_bytes * 2
               and (total < max_bytes or newline_count <= tail_lines + 1)):
            read_size = min(chunk_size, pos)
            pos -= read_size
            f.seek(pos)
            chunk = f.read(read_size)
            chunks.insert(0, chunk)
            total += len(chunk)
            newline_count += chunk.count(b"\n")
            chunk_size = min(chunk_size * 2, 65536)
        starts_on_boundary = True
        if pos > 0:
            f.seek(pos - 1)
            starts_on_boundary = f.read(1) == b"\n"
        return b"".join(chunks), pos, starts_on_boundary


def _truncate_complete_lines(text: str, max_bytes: int) -> tuple[str, bool]:
    """Keep at most the last ``max_bytes`` without publishing a partial first line."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text, False
    cut = len(raw) - max_bytes
    on_boundary = raw[cut - 1:cut] == b"\n"
    kept = raw[cut:]
    if not on_boundary:
        kept = kept.split(b"\n", 1)[1] if b"\n" in kept else b""
    return kept.decode("utf-8", errors="replace"), True


def _capture_log_snapshot(
    log_name: str, *, tail_lines: int, max_bytes: int = _MAX_LOG_BYTES, redact: bool = True,
) -> LogSnapshot:
    """Capture a log once and derive the summary tail and full-log views from that single read
    (a rotation between two reads would make the report look newer than the uploaded log)."""
    log_path = _resolve_log_path(log_name)
    if log_path is None:
        primary = _primary_log_path(log_name)
        tail = "(file empty)" if primary and primary.exists() else _missing_log_note(log_name)
        return LogSnapshot(path=None, tail_text=tail, full_text=None)

    try:
        size = log_path.stat().st_size
        if size == 0:  # truncated between _resolve_log_path and stat
            return LogSnapshot(path=log_path, tail_text="(file empty)", full_text=None)
        raw, start_offset, starts_on_boundary = _read_tail_bytes(
            log_path, size, max_bytes, tail_lines
        )
        all_text = raw.decode("utf-8", errors="replace")
        if redact:
            # The support scrub needs the complete logical field before either
            # the summary-line cap or full-log byte cap can remove its key.
            all_text = redact_debug_support_text(all_text)
        if start_offset and not starts_on_boundary:
            all_text = all_text.split("\n", 1)[1] if "\n" in all_text else ""
        tail_text = "".join(all_text.splitlines(keepends=True)[-tail_lines:]).rstrip("\n")
        full_text, capped = _truncate_complete_lines(all_text, max_bytes)
        truncated = capped or size > max_bytes
        if truncated:
            full_text = f"[... truncated — showing last ~{max_bytes // 1024}KB ...]\n{full_text}"
        return LogSnapshot(path=log_path, tail_text=tail_text, full_text=full_text)
    except Exception as exc:
        error = redact_debug_support_text(exc)
        return LogSnapshot(path=log_path, tail_text=f"(error reading: {error})", full_text=None)


# Logs the debug report tails, in output order. ``agent`` gets the full ``--lines`` budget;
# the rest are capped at 100 lines. Every log but ``errors`` is also uploaded in full.
_REPORT_LOGS = ("agent", "errors", "gateway", "gui", "desktop", "update", "handoff")
_FULL_LOGS = ("agent", "gateway", "gui", "desktop", "update", "handoff")


def _tail_budget(name: str, log_lines: int) -> int:
    return log_lines if name == "agent" else min(log_lines, 100)


def _capture_default_log_snapshots(
    log_lines: int, *, redact: bool = True) -> dict[str, LogSnapshot]:
    """Capture all logs used by debug-share exactly once."""
    return {
        name: _capture_log_snapshot(name, tail_lines=_tail_budget(name, log_lines), redact=redact)
        for name in _REPORT_LOGS}


def _capture_dump(redact: bool = True) -> str:
    """Run ``hgnull dump`` and return its stdout, force-redacted unless *redact* is False: the dump
    is upload-bound and quotes config values (e.g. ``fallback_providers``), so URL credentials are
    redacted too, as in the uploaded logs."""
    from hermes_cli.dump import run_dump
    capture = io.StringIO()
    with contextlib.redirect_stdout(capture), contextlib.suppress(SystemExit):
        run_dump(SimpleNamespace(show_keys=False))
    text = capture.getvalue()
    return redact_debug_support_text(text) if redact else text


def collect_debug_report(
    *, log_lines: int = 200, dump_text: str = "",
    log_snapshots: Optional[dict[str, LogSnapshot]] = None) -> str:
    """Build the summary debug report (system dump + log tails) as upload-ready text.

    ``dump_text`` is pre-captured dump output; when empty, ``hgnull dump`` is run internally.
    """
    buf = io.StringIO()
    buf.write(dump_text or _capture_dump())
    if log_snapshots is None:
        log_snapshots = _capture_default_log_snapshots(log_lines)
    # In-process sanitiser heal counters: populated only inside a process that ran agent turns
    # (gateway /debug share); a fresh CLI's errors.log tail carries the same escalation lines.
    with contextlib.suppress(Exception):
        # See #96870.
        from agent.agent_runtime_helpers import get_sanitizer_heal_stats
        heal_stats = get_sanitizer_heal_stats()
        if heal_stats:
            buf.write("\n\n--- transcript sanitiser heal counters ---\n")
            for sess, st in sorted(heal_stats.items()):
                buf.write(f"session {sess}: {st['heal_events']} heal events, "
                          f"{st['messages_healed']} messages healed, escalated={st['escalated']}\n")
    buf.write("\n")
    from hermes_cli.logs import LOG_FILES
    for name in _REPORT_LOGS:
        snap = log_snapshots.get(name)
        if snap is None:
            continue
        filename = LOG_FILES.get(name, f"{name}.log")
        buf.write(f"\n--- {filename} (last {_tail_budget(name, log_lines)} lines) ---\n"
                  f"{snap.tail_text}\n")
    return buf.getvalue()


# Nous-S3 envelope format id; the discord-support viewer keys off it.
_NOUS_BUNDLE_FORMAT = "hermes-debug-share/1"


def collect_share_bundle(log_lines: int = 200, redact: bool = True) -> dict[str, str]:
    """Collect the debug report + full logs as a label→text mapping.

    The dump header is prepended to each full log so every file is self-contained, and the
    redaction banner is prepended when ``redact`` is True.
    """
    dump_text = _capture_dump(redact=redact)
    log_snapshots = _capture_default_log_snapshots(log_lines, redact=redact)
    report = collect_debug_report(log_lines=log_lines, dump_text=dump_text,
                                  log_snapshots=log_snapshots)
    banner = _REDACTION_BANNER if redact else ""
    bundle: dict[str, str] = {"report": banner + report}
    from hermes_cli.logs import LOG_FILES
    for name in _FULL_LOGS:
        if full := log_snapshots[name].full_text:
            filename = LOG_FILES.get(name, f"{name}.log")
            bundle[filename] = banner + dump_text + f"\n\n--- full {filename} ---\n" + full
    return bundle


def build_nous_bundle(bundle: dict[str, str], redact: bool = True) -> bytes:
    """Gzip a :func:`collect_share_bundle` mapping into the Nous envelope (shape parsed by the
    discord-support viewer — keep it stable)."""
    envelope = {"format": _NOUS_BUNDLE_FORMAT, "redacted": bool(redact),
                "created": datetime.datetime.now(datetime.UTC).isoformat(),
                "files": bundle}
    return gzip.compress(json.dumps(envelope).encode("utf-8"))


@dataclass
class DebugShareResult:
    """Outcome of a ``debug share`` upload, so non-CLI callers can render real links."""
    urls: dict  # label -> paste URL (e.g. {"Report": "...", "agent.log": "..."})
    failures: list  # human-readable "label: error" strings for optional uploads
    redacted: bool  # whether force-mode redaction was applied before upload
    auto_delete_seconds: int  # retention window (uploads disabled in hgnull)
    report: str = ""  # the summary report text (kept for local fallback)


def build_debug_share(
        *, log_lines: int = 200, expiry: int = 1, redact: bool = True) -> DebugShareResult:
    """Upload the allowlisted public summary and return its URL.

    Shared by ``hgnull debug share`` and the dashboard ``POST /api/ops/debug-share``. The public
    paste never carries log text (#46006), so ``redact`` has nothing to act on here and the result
    always reports ``redacted=True``; full logs go only through ``--nous``. Blocking network I/O —
    callers inside an event loop must run it in a worker thread.
    """
    from hermes_cli.debug_summary import collect_public_summary
    del redact  # the summary is allowlisted; there is no free text to redact or leave raw
    _best_effort_sweep_expired_pastes()
    report = collect_public_summary(log_lines=log_lines)
    # Required: raises so callers can fall back to --local.
    urls = {"Report": upload_to_pastebin(report, expiry_days=expiry)}
    _schedule_auto_delete(list(urls.values()))
    return DebugShareResult(urls=urls, failures=[], redacted=True,
                            auto_delete_seconds=_AUTO_DELETE_SECONDS, report=report)


def _confirm_upload(args) -> bool:
    """Gate the actual upload: ``--yes`` proceeds unprompted, else ask an interactive [y/N]."""
    if bool(getattr(args, "yes", False)):
        return True
    if not sys.stdin.isatty():
        print("ERROR: Non-interactive mode requires --yes to confirm upload.\n"
              "       This prevents accidental exposure of personal data.\n"
              "       Use --local to view the report without uploading.", file=sys.stderr)
        sys.exit(1)
    try:
        answer = input("Upload debug report? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer in ("y", "yes"):
        return True
    print("Aborted.")
    return False


def run_debug_share(args):
    """Collect debug report + full logs, upload each, print URLs."""
    log_lines = getattr(args, "lines", 200)
    expiry = getattr(args, "expire", 1)
    redact = not getattr(args, "no_redact", False)

    if getattr(args, "local", False):
        # Same collector as the upload path so the output matches exactly; no network I/O.
        _best_effort_sweep_expired_pastes()
        print("Collecting debug report...")
        bundle = collect_share_bundle(log_lines=log_lines, redact=redact)
        print(bundle["report"])
        for title, label in (
            ("FULL agent.log", "agent.log"),
            ("FULL gateway.log", "gateway.log"),
            ("FULL gui.log", "gui.log"),
            ("FULL desktop.log", "desktop.log"),
            ("FULL update.log", "update.log"),
            ("FULL desktop-update-handoff.log", "desktop-update-handoff.log"),
        ):
            body = bundle.get(label)
            if body:
                print(f"\n\n{'=' * 60}")
                print(title)
                print(f"{'=' * 60}\n")
                print(body)
        return

    if getattr(args, "nous", False):
        return _run_debug_share_nous(args, log_lines=log_lines, redact=redact)
    print(_PRIVACY_NOTICE)
    if not redact:
        print("Note: --no-redact only affects --nous; the public summary never carries log text.\n")
    if not _confirm_upload(args):
        return
    print("Collecting debug summary...\nUploading...")
    try:
        result = build_debug_share(log_lines=log_lines, expiry=expiry, redact=redact)
    except RuntimeError as exc:
        print(f"\nUpload failed: {safe_detail(exc)}", file=sys.stderr)
        print("\nRun `hgnull debug share --local` to print the report instead.\n")
        sys.exit(1)
    label_width = max(len(k) for k in result.urls)
    print("\nDebug summary uploaded:")
    for label, url in result.urls.items():
        print(f"  {label:<{label_width}}  {url}")
    if result.failures:
        print(f"\n  (failed to upload: {', '.join(result.failures)})")
    dpaste_urls = [u for u in result.urls.values() if _is_dpaste_url(u)]
    if dpaste_urls:
        print(f"\n⚠️  {len(dpaste_urls)} of {len(result.urls)} upload(s) used a non-deletable fallback.")
    else:
        print(f"\n⏱  Pastes will auto-delete in {result.auto_delete_seconds // 3600} hours.")


_FULL_LOGS_HINT = ("If support needs the full logs, run `hgnull debug share --nous` "
                   "(private Nous storage, not a public paste).")


_NOUS_PRIVACY_NOTICE = """\
⚠️  --nous: This uploads your debug bundle to Nous-INTERNAL storage (AWS S3),
    NOT a public paste service. The following is included:
  • System info (OS, Python/hgnull version, provider, which API keys are
    configured — NOT the actual keys)
  • Full agent.log, gateway.log, and desktop.log (up to 512 KB each — likely
    contains conversation content, tool outputs, and file paths), plus
    update.log and desktop-update-handoff.log when present (update/hand-off
    output — the root cause of update failures)

  • The bundle is viewable only by Nous staff (and allowlisted Discord mods)
    via a Google-login-gated viewer.
  • It is NOT a public paste — there is no public URL to the contents.
  • It auto-deletes after 14 days.
"""


def run_debug_slash(cmd_original: str = "") -> None:
    """The classic CLI / TUI ``/debug [upload|nous [upload]|local]``: uploads only on ``upload``.

    Bare ``/debug`` / ``/debug nous`` print the privacy notice and upload nothing; adding
    ``upload`` sends to the public paste (or Nous-internal storage with ``nous``); ``local``
    renders to stdout and wins over everything else (never touches the network).
    """
    words = {w.lower() for w in cmd_original.split()[1:]}
    local = "local" in words
    nous = "nous" in words and not local
    if not local and ("upload" not in words or words - {"upload", "nous"}):
        # The notice must come BEFORE anything leaves the machine: a bare /debug is a request
        # for the report, not consent to publish it (#94876). Only `upload` [+ `nous`] consents,
        # so a refusal that contains the word (`/debug do not upload`) is not consent.
        print(_NOUS_PRIVACY_NOTICE if nous else _PRIVACY_NOTICE)
        print(f"Nothing was uploaded. Run `/debug {'nous upload' if nous else 'upload'}` to upload, "
              "or `/debug local` to view the report without uploading.")
        return
    # The explicit `upload` word is the consent (yes=True); input() would hang in prompt_toolkit.
    run_debug_share(SimpleNamespace(lines=200, expire=1, local=local, nous=nous, yes=True))


def _run_debug_share_nous(args, *, log_lines: int, redact: bool) -> None:
    """``hgnull debug share --nous``: gzip the same bundle into the Nous envelope → Nous-S3."""
    from hermes_cli.diagnostics_upload import share_to_nous
    print(_NOUS_PRIVACY_NOTICE)
    if not _confirm_upload(args):
        return
    if not redact:
        print("⚠️  --no-redact is set: secrets in your logs will NOT be redacted before upload.\n")
    print("Collecting debug report...")
    _best_effort_sweep_expired_pastes()
    bundle = collect_share_bundle(log_lines=log_lines, redact=redact)
    if redact:
        logger.info("hgnull debug share --nous: applied force-mode redaction before upload")
    print("Uploading to Nous diagnostics storage...")
    try:
        res = share_to_nous(build_nous_bundle(bundle, redact=redact))
    except Exception as exc:
        from pm.network import edge_block

        error = safe_detail(exc)
        cause = edge_block(exc) or "The Nous diagnostics service may be unavailable or not yet provisioned"
        print(f"\nNous upload failed: {error}\n\n{safe_detail(cause)}.\n"
              "Run `hgnull debug share --local` to print the report instead, "
              "or `hgnull debug share` to upload to a public paste service.\n", file=sys.stderr)
        sys.exit(1)
    view_url = res.get("viewUrl") or res.get("view_url")
    expires_at = res.get("expiresAt") or res.get("expires_at")
    print("\nDebug bundle uploaded to Nous (private):")
    print(f"  View URL  {view_url}" if view_url
          else f"  (no view URL returned; upload id: {res.get('id', '?')})")
    print(f"\n⏱  Auto-deletes at {expires_at} (14-day retention)." if expires_at
          else "\n⏱  Auto-deletes after 14 days.")
    print("\nDiagnostics bundle uploaded.")


def run_debug_delete(args):
    """Delete one or more paste URLs (disabled in hgnull)."""
    urls = getattr(args, "urls", [])
    if not urls:
        print("Usage: hgnull debug delete <url> [<url> ...]\n"
              "  External paste uploads/deletes are disabled in hgnull.")
        return
    for url in urls:
        try:
            if delete_paste(url):
                print(f"  ✓ Deleted: {display_endpoint(url)}")
            else:
                print(
                    "  ✗ Failed to delete: "
                    f"{display_endpoint(url)} (unexpected response)"
                )
        except ValueError as exc:
            print(f"  ✗ {safe_detail(exc)}")
        except Exception as exc:
            safe_url = display_endpoint(url)
            print(f"  ✗ Could not delete {safe_url}: {safe_detail(exc)}")


def run_debug(args):
    """Route debug subcommands (sweeping expired pastes opportunistically on every call)."""
    _best_effort_sweep_expired_pastes()
    handler = {"share": run_debug_share, "delete": run_debug_delete}.get(
        getattr(args, "debug_command", None))
    if handler is None:
        print(_DEBUG_USAGE)
    else:
        handler(args)


_DEBUG_USAGE = """\
Usage: hgnull debug <command>

Commands:
  share    Upload an allowlisted debug summary to a public paste (full logs: --nous)
  delete   Delete a previously uploaded paste

Options (share):
  --lines N    Log lines per file in the --local report (default: 200)
  --expire N   Retention in days (unused; uploads disabled in hgnull)
  --local      Print report locally
  --no-redact  Disable secret redaction of --local logs (default: redact)

Options (delete):
  <url> ...    One or more paste URLs to delete"""
