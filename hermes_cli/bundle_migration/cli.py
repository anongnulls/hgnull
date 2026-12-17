"""CLI preview, interactive confirmation, and argument dispatch for bundle migration."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from hermes_cli.bundle_migration.cleanup import migrate_from_source
from hermes_cli.bundle_migration.inspect import inspect_source_install
from hermes_cli.bundle_migration.models import MigrationResult, SourceInstallInspection


def _print_dry_run_preview(inspection: SourceInstallInspection, *, keep_checkout: bool, as_json: bool) -> None:
    if as_json:
        payload = {"dry_run": True, "would_delete_checkout": bool(inspection.can_delete_checkout and not keep_checkout)}
        payload.update(inspection.to_dict())
        print(json.dumps(payload))
        return
    if not inspection.found and not inspection.dangling_shims and not inspection.services:
        print("[dry-run] No source install or dangling source artifacts found.")
        return
    print("[dry-run] Planned bundle-safe source migration (no files modified):")
    if inspection.source_root:
        action = "DELETE" if (inspection.can_delete_checkout and not keep_checkout) else "KEEP"
        print(f"  Source checkout: {inspection.source_root} ({action})")
    if inspection.services:
        print(f"  Services to replace: {', '.join(s.identifier for s in inspection.services)}")
    shims = (*inspection.cli_shims, *inspection.dangling_shims)
    if shims:
        print(f"  CLI shims to remove: {', '.join(shims)}")
    if inspection.downgrade_risk.warning:
        print(f"  Warning: {inspection.downgrade_risk.warning}")
    for warning in inspection.warnings:
        if warning != inspection.downgrade_risk.warning:
            print(f"  Warning: {warning}")
    print(f"  User data preserved: {inspection.hermes_home}")


def _confirm_cli_migration(
    inspection: SourceInstallInspection,
    *,
    keep_checkout: bool,
    as_json: bool,
) -> bool:
    """Require explicit interactive ``yes`` confirmation unless ``--yes`` was supplied."""
    if as_json or not sys.stdin.isatty():
        err = "Confirmation required: pass --yes to run source migration non-interactively."
        if as_json:
            print(
                json.dumps(
                    MigrationResult(
                        ok=False,
                        status="refused",
                        source_root=inspection.source_root,
                        deleted_checkout=False,
                        error=err,
                    ).to_dict()
                )
            )
        else:
            print(err, file=sys.stderr)
        return False

    if inspection.source_root:
        will_delete = inspection.can_delete_checkout and not keep_checkout
        verb = "DELETE" if will_delete else "keep"
        print(f"Target source checkout: {inspection.source_root} (will {verb})")
        if will_delete:
            print("Close editors and stop Git jobs and other writers until migration finishes. "
                  "If the checkout cannot stay idle, cancel and use --keep-checkout.")
    if inspection.services:
        print(f"Source services to replace: {', '.join(s.identifier for s in inspection.services)}")
    if inspection.downgrade_risk.warning:
        print(f"WARNING: {inspection.downgrade_risk.warning}")
    print(f"User data ({inspection.hermes_home}) will NOT be touched.")
    try:
        reply = input("Type 'yes' to continue: ")
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        return False
    if reply.strip().lower() != "yes":
        print("Cancelled.", file=sys.stderr)
        return False
    return True


def _compatibility_refusal(inspection: SourceInstallInspection) -> bool:
    risk = getattr(inspection, "downgrade_risk", None)
    return bool(getattr(risk, "reasons", ()) or getattr(risk, "warning", None))


def cleanup_source_install_cli(args) -> int:
    """Handler shared by ``hgnull uninstall --migrate-from-source`` and ``python -m hermes_cli.bundle_migration``."""
    as_json = bool(getattr(args, "json", False))
    try:
        return _run_migration_cli(args, as_json=as_json)
    except (OSError, ValueError, RuntimeError) as exc:
        if as_json:
            print(json.dumps(MigrationResult(
                ok=False, status="refused", source_root=None, deleted_checkout=False, error=str(exc),
            ).to_dict()))
        else:
            print(f"Source migration refused: {exc}", file=sys.stderr)
        return 1


def _run_migration_cli(args, *, as_json: bool) -> int:
    running_app = Path(args.running_app_path) if getattr(args, "running_app_path", None) else None
    raw_migrate = getattr(args, "migrate_from_source", None)
    raw_source_root = getattr(args, "source_root", None)
    raw_explicit = raw_migrate if raw_migrate is not None else raw_source_root
    if raw_explicit is not None and not str(raw_explicit).strip():
        err = "Explicit source checkout path cannot be empty."
        if as_json:
            print(
                json.dumps(
                    MigrationResult(
                        ok=False,
                        status="refused",
                        source_root="",
                        deleted_checkout=False,
                        error=err,
                    ).to_dict()
                )
            )
        else:
            print(f"Error: {err}", file=sys.stderr)
        return 2
    explicit_src = Path(raw_explicit) if raw_explicit is not None else None
    commit_date_raw = getattr(args, "bundle_commit_date", None)
    commit_date = int(commit_date_raw) if commit_date_raw is not None else None
    keep_checkout = bool(getattr(args, "keep_checkout", False))
    explicit_keep_checkout = keep_checkout

    bundle_version = getattr(args, "bundle_version", None)
    bundle_commit = getattr(args, "bundle_commit", None)

    def _run_inspect() -> SourceInstallInspection:
        return inspect_source_install(
            explicit_source_root=explicit_src,
            running_app_path=running_app,
            bundle_version=bundle_version,
            bundle_commit=bundle_commit,
            bundle_commit_date=commit_date,
        )

    if getattr(args, "inspect_source_migration", False) or getattr(args, "command", None) == "inspect":
        inspection = _run_inspect()
        print(json.dumps(inspection.to_dict()) if as_json else json.dumps(inspection.to_dict(), indent=2))
        return 0

    if getattr(args, "dry_run", False):
        inspection = _run_inspect()
        _print_dry_run_preview(inspection, keep_checkout=keep_checkout, as_json=as_json)
        return 0

    if not getattr(args, "yes", False):
        inspection = _run_inspect()
        if not inspection.found and explicit_src is None and not inspection.dangling_shims and not inspection.services:
            res = MigrationResult(ok=True, status="nothing_to_migrate", source_root=None, deleted_checkout=False)
            print(json.dumps(res.to_dict()) if as_json else "Nothing to migrate.")
            return 0
        if (
            inspection.found
            and inspection.source_root
            and not keep_checkout
            and not inspection.can_delete_checkout
            and _compatibility_refusal(inspection)
        ):
            reasons = ", ".join(getattr(inspection.downgrade_risk, "reasons", ()) or ())
            error = (
                f"Refusing to switch {inspection.source_root} without explicit consent "
                f"({reasons or 'compatibility checks failed'}). Rerun with --keep-checkout to stop the "
                "source gateway and switch gateway & CLI only while keeping the checkout."
            )
            res = MigrationResult(
                ok=False,
                status="refused",
                source_root=inspection.source_root,
                deleted_checkout=False,
                warnings=tuple(getattr(inspection, "warnings", ()) or ()),
                error=error,
            )
            if as_json:
                print(json.dumps(res.to_dict()))
            else:
                print(f"Source migration did not complete (refused): {res.error}", file=sys.stderr)
                for warning in res.warnings:
                    if warning and warning != error:
                        print(f"Warning: {warning}", file=sys.stderr)
            return 1
        # A fetch during confirmation may make a checkout eligible for
        # removal. Never upgrade a displayed KEEP action to DELETE. Compatibility
        # refusals require explicit --keep-checkout consent before stopping a gateway.
        if not inspection.source_root or not _compatibility_refusal(inspection):
            keep_checkout = keep_checkout or not inspection.source_root or not inspection.can_delete_checkout
        if not keep_checkout:
            explicit_src = Path(inspection.source_root)
        if not _confirm_cli_migration(inspection, keep_checkout=keep_checkout, as_json=as_json):
            return 1

    result = migrate_from_source(
        source_root=explicit_src,
        delete_checkout=not keep_checkout,
        require_compatible_switch=not explicit_keep_checkout,
        force_stop=bool(getattr(args, "force_stop", False)),
        re_register_service=not bool(getattr(args, "no_reregister_service", False)),
        running_app_path=running_app,
        bundle_version=bundle_version,
        bundle_commit=bundle_commit,
        bundle_commit_date=commit_date,
    )
    if as_json:
        print(json.dumps(result.to_dict()))
    else:
        if result.ok:
            print(f"Source migration complete ({result.status}).")
            stopped_pids = getattr(result, "stopped_pids", ())
            removed_services = getattr(result, "removed_services", ())
            reregistered_services = getattr(result, "reregistered_services", ())
            for warning in getattr(result, "warnings", ()):
                if warning:
                    print(f"Warning: {warning}", file=sys.stderr)
            if stopped_pids:
                print(
                    "Stopped source gateway process(es): " + ", ".join(str(pid) for pid in stopped_pids) + "."
                )
            if removed_services:
                print("Removed source service(s): " + ", ".join(removed_services) + ".")
            if reregistered_services:
                print("Re-registered service(s): " + ", ".join(reregistered_services) + ".")
            if stopped_pids or removed_services:
                if reregistered_services:
                    print(
                        "Gateway handoff: source gateway service(s) now target the bundled runtime but were not "
                        "started. Start the gateway with `hgnull gateway start`."
                    )
                else:
                    print(
                        "Gateway handoff: no replacement gateway service was registered. Start the gateway "
                        "from the installed bundle with `hgnull gateway start`."
                    )
        else:
            print(f"Source migration did not complete ({result.status}): {result.error or ''}", file=sys.stderr)
            stopped_pids = getattr(result, "stopped_pids", ())
            removed_services = getattr(result, "removed_services", ())
            reregistered_services = getattr(result, "reregistered_services", ())
            for warning in getattr(result, "warnings", ()):
                if warning and warning not in (result.error or ""):
                    print(f"Warning: {warning}", file=sys.stderr)
            if stopped_pids:
                print(
                    "Stopped source gateway process(es): " + ", ".join(str(pid) for pid in stopped_pids) + ".",
                    file=sys.stderr,
                )
            if removed_services:
                print(
                    "Removed source service(s): " + ", ".join(removed_services) + ".",
                    file=sys.stderr,
                )
            if reregistered_services:
                print(
                    "Re-registered service(s): " + ", ".join(reregistered_services) + ".",
                    file=sys.stderr,
                )
            if stopped_pids or removed_services:
                if result.status == "failed":
                    if reregistered_services:
                        print(
                            "Checkout removal failed after gateway handoff; the remaining checkout may be partial "
                            "and is not a verified fallback. The re-registered service(s) target the bundled runtime.",
                            file=sys.stderr,
                        )
                    else:
                        print(
                            "Checkout removal failed after gateway handoff; the remaining checkout may be partial "
                            "and is not a verified fallback. Start a compatible bundled gateway before continuing.",
                            file=sys.stderr,
                        )
                elif reregistered_services:
                    print(
                        "The source checkout was retained. Resolve the refusal before starting a gateway; "
                        "the re-registered service(s) target the bundled runtime.",
                        file=sys.stderr,
                    )
                else:
                    print(
                        "The source checkout was retained. Restart a compatible gateway from it "
                        "(for example, run `.venv/bin/hgnull gateway start` in the checkout) before continuing.",
                        file=sys.stderr,
                    )
    return 0 if result.ok else 1
