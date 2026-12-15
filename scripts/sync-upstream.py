#!/usr/bin/env python3
"""Prepare an ephemeral scrubbed-baseline upstream sync for local review.

Fetch and merge in a temporary bare repository, using the recorded baseline
as the explicit ORT merge base. Copy only the filtered path set and conflict
stages to the fork. Never attach upstream ancestry or prune the user's Git data.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORT = REPO_ROOT / "SYNC_AUDIT_DIFF.md"
EPHEMERAL_BASE_REF = "refs/sync-upstream-tmp/base"
EPHEMERAL_TARGET_REF = "refs/sync-upstream-tmp/target"
FORBIDDEN_COMPONENTS = {
    ".agents", ".claude", ".cursor", ".cursorrules", ".codex", ".opencode",
    ".gemini", ".vscode", ".zed", ".gitmodules",
}
FORBIDDEN_ROOTS = {
    *FORBIDDEN_COMPONENTS, "CLAUDE.md", ".github/copilot-instructions.md", REPORT.name, "MERGE_REVIEW.md",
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


def run_git(
    *args: str, ok: tuple[int, ...] = (0,), input_bytes: bytes | None = None, repo: Path = REPO_ROOT,
) -> subprocess.CompletedProcess[bytes]:
    """Preserve path bytes and never replay remote messages or patch text."""
    result = subprocess.run(
        ["git", "--literal-pathspecs", *args],
        cwd=repo,
        input=input_bytes,
        stdin=None if input_bytes is not None else subprocess.DEVNULL,
        capture_output=True,
    )
    if result.returncode not in ok:
        raise RuntimeError(f"git {args[0]} failed (exit {result.returncode})")
    return result


def git(
    *args: str, ok: tuple[int, ...] = (0,), input_bytes: bytes | None = None, repo: Path = REPO_ROOT,
) -> str:
    return os.fsdecode(run_git(*args, ok=ok, input_bytes=input_bytes, repo=repo).stdout)


def nul_list(*args: str, repo: Path = REPO_ROOT) -> list[str]:
    output = git(*args, repo=repo)
    return output.removesuffix("\0").split("\0") if output else []


def paths(*args: str) -> set[str]:
    return set(nul_list(*args))


def changes(*revisions: str, repo: Path = REPO_ROOT) -> dict[str, str]:
    fields = nul_list("diff", *DIFF_OPTIONS, "--name-status", "-z", *revisions, "--", repo=repo)
    return dict(zip(fields[1::2], fields[::2], strict=True))


def unresolved() -> set[str]:
    return paths("diff", "--name-only", "--diff-filter=U", "-z", "--")


def git_dir() -> Path:
    raw = git("rev-parse", "--git-dir").strip()
    p = Path(raw)
    return p if p.is_absolute() else (REPO_ROOT / p)


def pending_operation() -> bool:
    gd = git_dir()
    return any((gd / marker).exists() for marker in (
        "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "REBASE_HEAD", "rebase-merge", "rebase-apply", "sequencer",
    ))


def covered_by(name: str, roots: set[str]) -> bool:
    while name:
        if name in roots:
            return True
        name = name.rpartition("/")[0]
    return False


def forbidden(name: str, protected: set[str], deleted: set[str]) -> bool:
    path = Path(name)
    return (
        covered_by(path_key(name), deleted)
        or re.match(r"^(?:skills/sync-[^/]+(?:/|$)|[^/]*_sync\.md$)", path_key(name)) is not None
        or (path.parts[0].lower() == ".github" and name not in protected)
        or (name != "AGENTS.md" and path.name.upper() in {"AGENTS.MD", "CLAUDE.MD"})
        or any(part.lower() in FORBIDDEN_COMPONENTS for part in path.parts)
    )


def verify_preflight(protected: set[str], deleted: set[str]) -> str:
    if any(key in os.environ for key in (
        "GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    )):
        raise RuntimeError("Run outside an overridden Git environment.")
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
    # Preserve the fork's attributes so checkout never activates upstream filters.
    protected.update(name for name in tracked if Path(name).name == ".gitattributes")
    if protected - tracked:
        raise RuntimeError("One or more protected paths are absent from HEAD.")
    if any(forbidden(name, protected, deleted) for name in tracked if covered_by(name, protected)):
        raise RuntimeError("Deletion and preservation rules overlap.")
    return head


def verify_absent(*commits: str) -> None:
    for sha in commits:
        if run_git("cat-file", "-e", sha, ok=(0, 1)).returncode == 0:
            raise RuntimeError(f"Raw upstream object {sha[:12]} is present in the fork.")


def path_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def validate_checkout(repo: Path, entries: dict[str, str]) -> None:
    # Git distinguishes names that can refer to the same file on other filesystems.
    seen = set()
    for name in entries:
        normalized = path_key(name)
        if normalized in seen:
            raise RuntimeError("The merge contains ambiguous checkout paths.")
        seen.add(normalized)
    if any(covered_by(name.rpartition("/")[0], seen) for name in seen):
        raise RuntimeError("The merge contains a file/directory collision.")
    for name, entry in entries.items():
        if entry.startswith("120000 "):
            target = git("cat-file", "blob", entry.split("\t", 1)[0].split()[2], repo=repo)
            destination = os.path.normpath(os.path.join(os.path.dirname(name), target))
            if os.path.isabs(destination) or destination == ".." or destination.startswith("../"):
                raise RuntimeError("An upstream symlink points outside the checkout.")


def tree_entries(repo: Path, tree: str) -> dict[str, str]:
    entries = nul_list("ls-tree", "-r", "-z", tree, repo=repo)
    return {entry.split("\t", 1)[1]: entry for entry in entries}


def write_tree(repo: Path, entries: dict[str, str]) -> str:
    # Feed NUL-delimited ls-tree records directly to the bare repo's index.
    git("read-tree", "--empty", repo=repo)
    records = b"".join(os.fsencode(record) + b"\0" for record in entries.values())
    git("update-index", "-z", "--index-info", repo=repo, input_bytes=records)
    return git("write-tree", repo=repo).strip()


def prepare_merge(
    repo: Path, head: str, base: str, target: str, protected: set[str], deleted: set[str],
) -> tuple[str, int, set[str], set[str], dict[str, list[str]]]:
    """Merge filtered trees without checking out upstream files, even on conflicts."""
    removed = set()

    def filtered(tree: str) -> dict[str, str]:
        keep = {}
        for name, entry in tree_entries(repo, tree).items():
            if (
                forbidden(name, protected, deleted)
                or entry.startswith("160000 ")
                or Path(name).name.lower() in {".gitattributes", "agents.md"}
            ):
                removed.add(name)
            else:
                keep[name] = entry
        return keep

    clean_base = write_tree(repo, filtered(base))
    clean_target = write_tree(repo, filtered(target))
    merge = run_git(
        "merge-tree", "--write-tree", "--no-messages", "-z", "-X", "find-renames=75%",
        f"--merge-base={clean_base}", head, clean_target, ok=(0, 1), repo=repo,
    )
    tree, *stages = os.fsdecode(merge.stdout).removesuffix("\0").split("\0")
    entries = filtered(tree)
    # Restore entire directories, including additions/deletions under protected roots.
    entries = {name: entry for name, entry in entries.items() if not covered_by(name, protected)}
    entries.update({
        name: entry for name, entry in tree_entries(repo, head).items() if covered_by(name, protected)
    })
    validate_checkout(repo, entries)
    conflicts: dict[str, list[str]] = {}
    initial = set()
    for stage in stages:
        name = stage.split("\t", 1)[1]
        initial.add(name)
        if not covered_by(name, protected) and not forbidden(name, protected, deleted):
            conflicts.setdefault(name, []).append(stage)
    if bool(initial) != bool(merge.returncode):
        raise RuntimeError("Inconsistent conflict information from Git.")
    return write_tree(repo, entries), merge.returncode, initial, removed, conflicts


def stage_merge(repo: Path, head: str, tree: str, conflicts: dict[str, list[str]]) -> None:
    # Only import reachable trees/blobs from the sanitized result, plus the
    # individual conflict versions needed for manual resolution. No commit refs.
    objects = [tree, "^" + head]
    index_records = []
    for name, stages in conflicts.items():
        objects.extend(stage.split(" ", 2)[1] for stage in stages)
        index_records.extend(["0 " + "0" * 40 + "\t" + name, *stages])
    pack = run_git(
        "pack-objects", "--stdout", "--revs", repo=repo, input_bytes=("\n".join(objects) + "\n").encode(),
    ).stdout
    git("unpack-objects", "--strict", input_bytes=pack)
    if (
        git("branch", "--show-current").strip() != "main"
        or git("rev-parse", "HEAD").strip() != head
        or pending_operation()
        or git("status", "--porcelain", "--untracked-files=all")
    ):
        raise RuntimeError("The checkout changed during sync.")
    git("read-tree", "-m", "-u", head, tree)
    if index_records:
        git("update-index", "-z", "--index-info", input_bytes=os.fsencode("\0".join(index_records) + "\0"))
    if unresolved() != set(conflicts):
        raise RuntimeError("Failed to stage all conflicts.")


def diff_signals(
    delta: dict[str, str], revisions: list[str], manifest: dict, repo: Path = REPO_ROOT,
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
            "--output-indicator-new=>", "--diff-filter=AMT", *revisions, "--", *batch, repo=repo,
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
    if contract.get("historyMode") != "scrubbed-baseline":
        raise RuntimeError("Expected scrubbed-baseline history.")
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
    deleted.update({path_key(name) for name in deleted})
    head = verify_preflight(protected, deleted)
    source = ref.lower() if is_sha else f"refs/tags/{ref}"

    verify_absent(baseline_commit)
    upstream = git("remote", "get-url", "upstream").strip()
    if not os.path.isabs(upstream) and ":" not in upstream:
        upstream = str(REPO_ROOT / upstream)

    with tempfile.TemporaryDirectory(prefix="upstream-") as temp:
        repo = Path(temp)
        git("init", "--bare", "--quiet", repo=repo)
        git(
            "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--", upstream,
            f"{baseline_commit}:{EPHEMERAL_BASE_REF}", f"{source}:{EPHEMERAL_TARGET_REF}", repo=repo,
        )
        base_sha = git("rev-parse", "--verify", f"{EPHEMERAL_BASE_REF}^{{commit}}", repo=repo).strip()
        target_sha = git("rev-parse", "--verify", f"{EPHEMERAL_TARGET_REF}^{{commit}}", repo=repo).strip()
        if base_sha != baseline_commit or (is_sha and target_sha != source):
            raise RuntimeError("Fetched revision does not match the requested SHA.")
        if target_sha == base_sha:
            raise RuntimeError("Requested revision matches current baselineCommit. No changes were made.")
        verify_absent(target_sha)
        incoming = changes(base_sha, target_sha, repo=repo)
        tripwire_paths = sorted(
            name for name in incoming
            if Path(name).name.upper() in {"AGENTS.MD", "CLAUDE.MD", ".GITMODULES"}
        )
        incoming_signals = diff_signals(incoming, [base_sha, target_sha], manifest, repo=repo)

        # The temporary repo can read the fork. The fork never uses the unfiltered
        # object database, even if a fetch, merge, or verification step fails.
        objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects").removesuffix("\n")
        (repo / "objects/info/alternates").write_bytes(os.fsencode(objects) + b"\n")
        tree, exit_code, initial_conflicts, removed, conflicts = prepare_merge(
            repo, head, base_sha, target_sha, protected, deleted,
        )
        writes = {path_key(name) for name, status in incoming.items() if status != "D"}
        writes.update(path_key(name) for name in changes(head, tree, repo=repo))
        ignored = {path_key(name) for name in paths("ls-files", "-z", "--others", "--ignored", "--exclude-standard")}
        if any(covered_by(name, ignored) for name in writes) or any(covered_by(name, writes) for name in ignored):
            raise RuntimeError("An incoming change overlaps an ignored local file.")
        stage_merge(repo, head, tree, conflicts)

    verify_absent(base_sha, target_sha)
    if git("rev-parse", "HEAD").strip() != head:
        raise RuntimeError("HEAD changed unexpectedly during sync.")
    git("diff", "--cached", "--quiet", head, "--", *sorted(protected))
    git("diff", "--quiet", "--", *sorted(protected))
    remaining = paths("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if any(forbidden(p, protected, deleted) for p in remaining):
        raise RuntimeError("The staged sync retains files scheduled for removal.")
    if any(os.path.lexists(REPO_ROOT / path) for path in deleted):
        raise RuntimeError("A local file or directory remains at an excluded path.")

    staged = changes("--cached", head)
    result = {
        "historyMode": "scrubbed-baseline",
        "head": head,
        "previousBaseline": base_sha,
        "target": target_sha,
        "mergeTreeExit": exit_code,
        "incoming": incoming,
        "staged": staged,
        "restored": sorted(protected),
        "removed": sorted(removed),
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
            "Raw upstream commits and refs stayed in a temporary bare repository.\n"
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
