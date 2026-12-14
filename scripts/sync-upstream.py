#!/usr/bin/env python3
"""Prepare an ephemeral scrubbed-baseline upstream sync for local review.

Fetches the pinned upstream baseline and requested upstream target ephemerally
(with --no-tags), constructs a single synthetic delta commit between them, and
applies it onto HEAD via ORT `git cherry-pick --no-commit -X find-renames=75%`
without attaching any raw upstream parent commit. Runs the strip-manifest
quarantine sweep, restores all protected stubs and theme overrides, purges
ephemeral refs/FETCH_HEAD/ORIG_HEAD via `git gc --prune=now`, verifies zero raw
upstream commits remain in .git/objects, and writes `SYNC_AUDIT_DIFF.md`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORT = REPO_ROOT / "SYNC_AUDIT_DIFF.md"
EPHEMERAL_BASE_REF = "refs/sync-upstream-tmp/base"
EPHEMERAL_TARGET_REF = "refs/sync-upstream-tmp/target"
FORBIDDEN_ROOTS = {
    ".agents", ".claude", ".cursor", ".cursorrules", ".codex", ".opencode",
    ".gemini", ".vscode", ".zed", "CLAUDE.md",
    ".github/copilot-instructions.md", REPORT.name, "MERGE_REVIEW.md",
}
DANGEROUS_UNICODE_RE = re.compile(r"[\u202A-\u202E\u2066-\u2069\U000E0000-\U000E007F]")
URL_RE = re.compile(r"https?://([^\s\"'`<>()\[\]]+)", re.IGNORECASE)
LOOPBACK_URL_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\]|::1)(?:[:/]|$)", re.IGNORECASE)

NETWORK_API_RE = re.compile(
    r"\b(?:"
    r"urllib\.request\.urlopen|urllib\.request\.Request|http\.client\.HTTP(?:S)?Connection|"
    r"requests\.(?:get|post|put|patch|delete|head|request|Session)\s*\(|"
    r"httpx\.(?:get|post|put|patch|delete|head|request|Client|AsyncClient)\s*\(|"
    r"aiohttp\.ClientSession|socket\.create_connection|websockets\.connect|"
    r"fetch\s*\(|https?\.(?:request|get)\s*\(|net\.(?:connect|createConnection)\s*\(|"
    r"tls\.connect\s*\(|dgram\.createSocket\s*\(|new\s+WebSocket\s*\(|dns\.resolve|undici"
    r")"
)
SUBPROCESS_RE = re.compile(
    r"\b(?:subprocess|Popen|spawn(?:Sync)?|exec(?:File)?(?:Sync)?|child_process|"
    r"os\.(?:popen|system)|autoUpdate\w*|checkForUpdates|postinstall|preinstall)\b", re.I
)
STATE_RE = re.compile(
    r"~[/\\]|\b(?:HOME|homedir|expanduser|Path\.home|keychain|LaunchAgents|"
    r"writeFile\w*|write_text|write_bytes|mkdir|NSUserDefaults|SecItem\w+)\b|\.(?:bashrc|zshrc)", re.I
)
UI_RE = re.compile(
    r"#[a-f0-9]{3,8}\b|\b(?:rgb|hsl|oklch|theme|border|shadow|color|dialog|"
    r"onboarding|oauth|login|window|webview|stylesheet)\b", re.I
)
LICENSE_PROVENANCE_RE = re.compile(
    r"(?:sourceMappingURL=data:|slack\.com/archives/|CLAUDE_CODE_|"
    r"\b(?:GPL|AGPL|SSPL|BSL-1\.1|BUSL|PolyForm|CC-BY-NC|Fair Source|Commons-Clause)\b|"
    r"Ported from|Forked from|CLIENT_ID\s*=|apps\.googleusercontent\.com)",
    re.I,
)
DIFF_OPTIONS = [
    "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames",
    "--ignore-submodules=none", "--diff-algorithm=myers",
]


def compile_banned_domain(entry: str) -> re.Pattern[str]:
    escaped = re.escape(entry)
    if "://" in entry or "/" in entry or "@" in entry:
        return re.compile(rf"{escaped}(?![A-Za-z0-9._-])", re.IGNORECASE)
    return re.compile(rf"(?<![A-Za-z0-9-]){escaped}(?![A-Za-z0-9-])", re.IGNORECASE)


def run_git(*args: str, ok: tuple[int, ...] = (0,), input_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """Preserve path bytes and never replay remote messages or patch text."""
    result = subprocess.run(
        ["git", "--literal-pathspecs", *args],
        cwd=REPO_ROOT,
        input=input_bytes,
        stdin=None if input_bytes is not None else subprocess.DEVNULL,
        capture_output=True,
    )
    if result.returncode not in ok:
        raise RuntimeError(f"git {args[0]} failed (exit {result.returncode})")
    return result


def git(*args: str, ok: tuple[int, ...] = (0,), input_bytes: bytes | None = None) -> str:
    return os.fsdecode(run_git(*args, ok=ok, input_bytes=input_bytes).stdout)


def nul_list(*args: str) -> list[str]:
    output = git(*args)
    return output.removesuffix("\0").split("\0") if output else []


def paths(*args: str) -> set[str]:
    return set(nul_list(*args))


def changes(*revisions: str) -> dict[str, str]:
    fields = nul_list("diff", *DIFF_OPTIONS, "--name-status", "-z", *revisions, "--")
    return dict(zip(fields[1::2], fields[::2], strict=True))


def unresolved() -> set[str]:
    return paths("diff", "--name-only", "--diff-filter=U", "-z", "--")


def git_dir() -> Path:
    raw = git("rev-parse", "--git-dir").strip()
    p = Path(raw)
    return p if p.is_absolute() else (REPO_ROOT / p)


def pending_operation() -> bool:
    gd = git_dir()
    return any((gd / marker).exists() for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REBASE_HEAD"))


def covered_by(name: str, roots: set[str]) -> bool:
    while name:
        if name in roots:
            return True
        name = name.rpartition("/")[0]
    return False


def forbidden(name: str, protected: set[str], deleted: set[str]) -> bool:
    path = Path(name)
    return (
        covered_by(name, deleted)
        or (path.parts[0] == ".github" and name not in protected)
        or (name != "AGENTS.md" and path.name.upper() in {"AGENTS.MD", "CLAUDE.MD"})
        or name == ".gitmodules"
    )


def verify_preflight(protected: set[str], deleted: set[str]) -> str:
    if git("branch", "--show-current").strip() != "main":
        raise RuntimeError("Run on main.")
    if pending_operation() or git("status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError("Finish the pending operation or clean the working tree first.")
    if os.path.lexists(REPORT):
        raise RuntimeError(f"Remove the previous {REPORT.name} first.")
    if git("remote", "get-url", "--push", "--all", "upstream").splitlines() != ["no_push"]:
        raise RuntimeError("The upstream remote must have a single no_push push URL.")
    # Enforce tagOpt --no-tags on upstream so upstream tags are never silently fetched.
    git("config", "remote.upstream.tagOpt", "--no-tags")
    if not git("config", "--get", "user.name").strip() or not git("config", "--get", "user.email").strip():
        raise RuntimeError("Configure a Git author name and email first.")
    head = git("rev-parse", "--verify", "HEAD").strip()
    tracked = paths("ls-tree", "-r", "-t", "--name-only", "-z", head)
    if protected - tracked:
        raise RuntimeError("One or more protected paths are absent from HEAD.")
    if any(forbidden(name, protected, deleted) for name in tracked if covered_by(name, protected)):
        raise RuntimeError("Deletion and preservation rules overlap.")
    return head


def sweep(protected: set[str], deleted: set[str]) -> list[str]:
    removed = sorted(p for p in paths("ls-files", "-z") if forbidden(p, protected, deleted))
    for start in range(0, len(removed), 128):
        git("rm", "-rf", "--", *removed[start:start + 128])
    git("restore", "--no-overlay", "--source=HEAD", "--staged", "--worktree", "--", *sorted(protected))
    git("diff", "--cached", "--quiet", "HEAD", "--", *sorted(protected))
    git("diff", "--quiet", "--", *sorted(protected))
    remaining = paths("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if any(forbidden(p, protected, deleted) for p in remaining):
        raise RuntimeError("The staged sync retains files scheduled for removal.")
    if any(os.path.lexists(REPO_ROOT / path) for path in deleted):
        raise RuntimeError("A local file or directory remains at an excluded path.")
    return removed


def cleanup_ephemeral_objects(raw_commits: list[str], *, assert_purged: bool) -> None:
    for ref in (EPHEMERAL_BASE_REF, EPHEMERAL_TARGET_REF):
        run_git("update-ref", "-d", ref, ok=(0, 1))
    gd = git_dir()
    for state_file in ("FETCH_HEAD", "ORIG_HEAD", "CHERRY_PICK_HEAD", "MERGE_HEAD"):
        p = gd / state_file
        if p.exists():
            p.unlink()
    # Expire reflogs for deleted ephemeral refs and prune unreachable upstream objects immediately.
    run_git("reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all", ok=(0, 1))
    run_git("gc", "--prune=now", ok=(0,))
    if assert_purged:
        for sha in raw_commits:
            if not sha:
                continue
            probe = run_git("cat-file", "-e", sha, ok=(0, 1))
            if probe.returncode == 0:
                raise RuntimeError(f"Raw upstream object {sha[:12]} remained in .git/objects after prune.")


def diff_signals(
    delta: dict[str, str], revisions: list[str], manifest: dict,
) -> list[dict]:
    """Record line locations and categories without copying upstream text."""
    domains = [compile_banned_domain(entry) for entry in manifest["bannedDomains"]]
    deps = [
        re.compile(rf"""["']{re.escape(dep)}["'\[\]=<>~;\s]""", re.I)
        for group in manifest["bannedDependencies"].values() for dep in group
    ]
    selectors = {
        "trojan-source-unicode": DANGEROUS_UNICODE_RE,
        "network-api": NETWORK_API_RE,
        "subprocess-or-update": SUBPROCESS_RE,
        "filesystem-or-state": STATE_RE,
        "appearance-or-ui": UI_RE,
        "license-or-provenance": LICENSE_PROVENANCE_RE,
    }
    events = []
    files = [
        name for name, status in delta.items()
        if status in {"A", "M", "T"}
        and Path(name).name.upper() not in {"AGENTS.MD", "CLAUDE.MD", "SKILL.MD"}
    ]
    for start in range(0, len(files), 128):
        batch = files[start:start + 128]
        headers_expected = [path for path in batch for _ in range(2 if delta[path] == "T" else 1)]
        patch = git(
            "diff", *DIFF_OPTIONS, "--unified=0", "--inter-hunk-context=0",
            "--output-indicator-new=>", "--diff-filter=AMT", *revisions, "--", *batch,
        )
        headers = 0
        name = ""
        number = 0
        for line in patch.split("\n"):
            if line.startswith("diff --git "):
                if headers >= len(headers_expected):
                    raise RuntimeError("Unexpected patch header.")
                name = headers_expected[headers]
                headers += 1
                number = 0
                continue
            if line.startswith("Binary files "):
                events.append({"path": name, "kind": "binary"})
                continue
            if line.startswith("@@ "):
                number = int(line.split(" +", 1)[1].split(",", 1)[0].split(" ", 1)[0])
                continue
            if not line.startswith(">"):
                continue
            text = line[1:]
            kinds = [label for label, pattern in selectors.items() if pattern.search(text)]
            if any(not LOOPBACK_URL_RE.match(m.group()) for m in URL_RE.finditer(text)):
                kinds.append("outbound-url")
            if any(pattern.search(text) for pattern in domains):
                kinds.append("banned-domain")
            if any(pattern.search(text) for pattern in deps):
                kinds.append("banned-dep")
            if kinds:
                events.append({"path": name, "line": number, "kinds": kinds})
            number += 1
        if headers != len(headers_expected):
            raise RuntimeError("Incomplete patch coverage.")
    return events


def sync(ref: str, is_sha: bool) -> int:
    def load(name: str) -> dict:
        return json.loads((REPO_ROOT / name).read_text(encoding="utf-8"))

    contract = load("gnull-contract.json")
    policy = contract["refPolicy"]
    if (is_sha and not policy["allowSha"]) or not re.fullmatch(
        policy["shaRegex" if is_sha else "tagRegex"], ref
    ):
        print("Invalid release tag or commit SHA.", file=sys.stderr)
        return 2

    baseline_commit = str(contract.get("baselineCommit") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", baseline_commit):
        raise RuntimeError("gnull-contract.json must declare a valid 40-char baselineCommit.")

    manifest = load("strip-manifest.json")
    stubs = load("fork-stubs-manifest.json")
    overrides = {entry["path"] for entry in stubs["themeOverrides"]}
    protected = {
        "AGENTS.md", "gnull-contract.json", "strip-manifest.json", "fork-stubs-manifest.json",
        *manifest["preserveWorkflows"], *stubs["protectedStubs"], *contract["securityModules"],
        *stubs.get("preserveUntouched", []), *overrides,
    }
    deleted = FORBIDDEN_ROOTS.union(rel.rstrip("/") for rel in manifest["deletePaths"])
    head = verify_preflight(protected, deleted)
    source = ref.lower() if is_sha else f"refs/tags/{ref}"

    # Verify HEAD does not already contain the raw upstream baseline or target before fetching.
    base_sha = ""
    target_sha = ""
    synthetic_commit = ""
    raw_objects_to_purge: list[str] = []
    try:
        git("fetch", "--no-tags", "--no-recurse-submodules", "upstream", f"{baseline_commit}:{EPHEMERAL_BASE_REF}")
        base_sha = git("rev-parse", "--verify", f"{EPHEMERAL_BASE_REF}^{{commit}}").strip()
        if base_sha != baseline_commit:
            raise RuntimeError("Fetched baseline does not match gnull-contract.json baselineCommit.")

        git("fetch", "--no-tags", "--no-recurse-submodules", "upstream", f"{source}:{EPHEMERAL_TARGET_REF}")
        target_sha = git("rev-parse", "--verify", f"{EPHEMERAL_TARGET_REF}^{{commit}}").strip()
        if is_sha and target_sha != source:
            raise RuntimeError("Fetched commit does not match the requested SHA.")
        if target_sha == base_sha:
            raise RuntimeError("Requested revision matches current baselineCommit. No changes were made.")

        raw_objects_to_purge = [base_sha, target_sha]
        incoming = changes(base_sha, target_sha)

        # Tripwire: record any upstream touches to AGENTS.md, CLAUDE.md, or .gitmodules.
        tripwire_paths = sorted(
            name for name in incoming
            if name == ".gitmodules" or Path(name).name.upper() in {"AGENTS.MD", "CLAUDE.MD"}
        )

        # Abort before mutating the worktree if an incoming change overlaps an ignored local file.
        writes = {name for name, status in incoming.items() if status != "D"}
        ignored = paths("ls-files", "-z", "--others", "--ignored", "--exclude-standard")
        if any(covered_by(name, ignored) for name in writes) or any(covered_by(name, writes) for name in ignored):
            raise RuntimeError("An incoming change overlaps an ignored local file.")

        incoming_signals = diff_signals(incoming, [base_sha, target_sha], manifest)

        # Collapse the upstream delta (base_sha -> target_sha) into a single ephemeral commit
        # whose tree is target_sha^{tree} and sole parent is base_sha, then apply it cleanly
        # via ORT `git cherry-pick --no-commit -X find-renames=75%` without attaching any
        # upstream parent commit to HEAD.
        target_tree = git("rev-parse", "--verify", f"{target_sha}^{{tree}}").strip()
        synthetic_commit = git(
            "commit-tree", target_tree, "-p", base_sha,
            input_bytes=b"ephemeral upstream delta\n",
        ).strip()
        raw_objects_to_purge.append(synthetic_commit)

        cherry = run_git(
            "cherry-pick", "--no-commit", "--strategy=ort", "-X", "find-renames=75%",
            synthetic_commit, ok=(0, 1),
        )
        initial_conflicts = unresolved()
        if cherry.returncode and not initial_conflicts:
            raise RuntimeError("Cherry-pick failed without resolvable index conflicts.")

        removed = sweep(protected, deleted)
        conflicts = unresolved()
        if git("rev-parse", "HEAD").strip() != head:
            raise RuntimeError("HEAD changed unexpectedly during sync.")
    finally:
        # Always delete ephemeral refs, FETCH_HEAD, ORIG_HEAD, CHERRY_PICK_HEAD and prune raw objects.
        # Only assert zero raw objects when we did not abort with pre-existing local objects.
        cleanup_ephemeral_objects(raw_objects_to_purge, assert_purged=bool(raw_objects_to_purge))

    staged = changes("--cached", head)
    result = {
        "historyMode": "scrubbed-baseline",
        "head": head,
        "previousBaseline": base_sha,
        "target": target_sha,
        "cherryPickExit": cherry.returncode,
        "incoming": incoming,
        "staged": staged,
        "restored": sorted(protected),
        "removed": removed,
        "tripwirePaths": tripwire_paths,
        "changedThemeOverrides": sorted(name for name in incoming if covered_by(name, overrides)),
        "initialConflicts": sorted(initial_conflicts),
        "unresolved": sorted(conflicts),
        "incomingSignals": incoming_signals,
        "stagedSignals": diff_signals(staged, ["--cached", head], manifest),
    }
    data = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True)
    data = data.replace("`", "\\u0060").replace("<", "\\u003c").replace(">", "\\u003e")
    with REPORT.open("x", encoding="utf-8") as output:
        output.write(
            "# Pending upstream sync (`scrubbed-baseline`)\n\n"
            "File paths below are quoted verbatim from Git diff metadata (`--no-renames`).\n"
            "Ephemeral upstream refs and raw upstream commits have been pruned from `.git/objects`.\n"
            "Review incoming and staged paths, including licenses, lockfiles, binary assets,\n"
            "`tripwirePaths` (`AGENTS.md`/`.gitmodules`), and restored files.\n\n"
            "```json\n" + data + "\n```\n\n"
            "Resolve any remaining conflicts, update `baselineCommit`/`baselineTag` in\n"
            "`gnull-contract.json` and `strip-manifest.json`, reconcile lockfiles with\n"
            "lifecycle scripts disabled, run `just check`, and remove this temporary summary\n"
            "before committing.\n"
        )
    print(f"Wrote {REPORT.name}. Unresolved conflicts: {len(conflicts)}.")
    return 1 if conflicts else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare an ephemeral scrubbed-baseline hgnull upstream sync.", allow_abbrev=False)
    parser.add_argument("tag", nargs="?", help="Dated release tag.")
    parser.add_argument("--sha", help="Full 40-character commit SHA.")
    args = parser.parse_args(argv)
    if (args.tag is None) == (args.sha is None):
        parser.error("Provide exactly one release tag or --sha <commit>.")
    try:
        return sync(args.tag if args.tag is not None else args.sha, args.sha is not None)
    except (RuntimeError, ValueError, KeyError, TypeError, OSError, re.error) as error:
        print(f"Sync incomplete: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
