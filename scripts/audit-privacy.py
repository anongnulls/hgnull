#!/usr/bin/env python3
"""Check dependency policy, source, application assets and build outputs.

Manifest inputs:
  - strip-manifest.json (deletePaths, deleteWorkflowGlobs, preserveWorkflows,
    bannedDependencies, vendoredOverrides, bannedDomains)
  - fork-stubs-manifest.json (protectedStubs, preserveUntouched)

Uses the Python standard library and Node for repository checks.
Fails closed if compiled frontend dist bundles are missing unless --allow-missing-dist is passed.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
from html.parser import HTMLParser
import json
import os
import plistlib
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent

DOMAIN_ALLOWLIST_FILES: frozenset[str] = frozenset(
    {
        "scripts/audit-privacy.py",
        "scripts/sync-upstream.py",
        "scripts/test-egress.py",
        "strip-manifest.json",
        "fork-stubs-manifest.json",
        "PRIVACY_AUDIT.md",
        "SECURITY.md",
        "ARCHITECTURE.md",
        "THIRD_PARTY_LICENSES.txt",
    }
)

# Upstream synthetic docstring/fixture files that contain non-personal placeholder paths or
# historical git author emails from upstream commits.
PERSONAL_CHECK_ALLOWLIST_FILES: frozenset[str] = frozenset(
    {
        "scripts/audit-privacy.py",
        "nix/checks.nix",
        "ui-tui/scripts/visual/render.tsx",
        "tests/gateway/test_status.py",
        "tests/tools/test_file_tools.py",
    }
)

BINARY_SUFFIXES = {".heic", ".heif", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".wav", ".ogg", ".tflite"}
JS_WORKSPACES = (".", "apps/shared", "ui-tui", "ui-tui/packages/hgnull-ink", "web")


# Trojan Source bidi overrides/isolates + invisible Unicode Tag block (prompt-injection channel).
DANGEROUS_UNICODE_RE = re.compile(r"[\u202A-\u202E\u2066-\u2069\u061C\u200E\u200F\U000E0000-\U000E007F]")
RGI_SUBDIVISION_FLAG_RE = re.compile(r"\U0001F3F4[\U000E0061-\U000E007A]{5,6}\U000E007F")

PERSONAL_LEAKAGE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"/Users/(?!(?:x|u|a|me|Alice|alice|bob|demo|username|yourname)/)[A-Za-z0-9_][A-Za-z0-9._-]*/"),
        "macOS absolute user path (/Users/...)",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9_.$/>\]])/home/(?!(?:x|u|a|me|Alice|alice|bob|demo|user|username|yourname|hermes|hgnull|runner|test-user|hermes-check|ubuntu)/)[A-Za-z0-9_][A-Za-z0-9._-]*/"
        ),
        "Linux absolute user path (/home/...)",
    ),
    (
        re.compile(
            r"(?i)C:\\Users\\(?!(?:x|u|a|me|alice|bob|demo|user|username|yourname|john|first~1\.las|runner~1)\\)[A-Za-z0-9_][A-Za-z0-9._-]*\\"
        ),
        "Windows absolute user path (C:\\Users\\...)",
    ),
)

REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Finding:
    rule: str
    file: str
    detail: str
    line: int | None = None


def normalize_py_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def compile_banned_domain(entry: str) -> tuple[re.Pattern[str], str]:
    escaped = re.escape(entry)
    if "://" in entry or "/" in entry or "@" in entry:
        pat = re.compile(rf"{escaped}(?![A-Za-z0-9._-])", re.IGNORECASE)
        return pat, f"Banned endpoint ({entry})"
    # Leading '.' on subdomains (e.g. sub.example.com) is outside [A-Za-z0-9-], so a single
    # negative lookbehind matches both apex and arbitrary subdomains in linear O(n) time.
    pat = re.compile(
        rf"(?<![A-Za-z0-9-]){escaped}(?![A-Za-z0-9-])",
        re.IGNORECASE,
    )
    return pat, f"Banned domain ({entry})"


def is_test_or_fixture_path(rel: str) -> bool:
    parts = rel.split("/")
    if parts[0] in {"tests", "tests-js"}:
        return True
    if "__tests__" in parts or "testkit" in parts:
        return True
    name = parts[-1]
    if (
        name.endswith(".test.ts")
        or name.endswith(".test.tsx")
        or name.endswith(".spec.ts")
        or name.endswith(".spec.tsx")
        or name.endswith(".browser.test.tsx")
        or name.endswith(".fixture.ts")
        or (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
    ):
        return True
    return False


def load_manifests() -> tuple[dict, dict]:
    strip_path = REPO_ROOT / "strip-manifest.json"
    stubs_path = REPO_ROOT / "fork-stubs-manifest.json"
    strip_manifest = json.loads(strip_path.read_text(encoding="utf-8"))
    stubs_manifest = json.loads(stubs_path.read_text(encoding="utf-8"))

    if strip_manifest.get("version") != 2:
        raise ValueError(f"strip-manifest.json must declare version === 2, found {strip_manifest.get('version')!r}.")
    banned_deps = strip_manifest.get("bannedDependencies", {})
    if not isinstance(banned_deps, dict) or not banned_deps.get("python") or not (banned_deps.get("js") or banned_deps.get("javascript")):
        raise ValueError("strip-manifest.json must declare non-empty bannedDependencies.{python,js}.")
    if not strip_manifest.get("bannedDomains"):
        raise ValueError("strip-manifest.json must declare a non-empty bannedDomains array.")
    return strip_manifest, stubs_manifest


FORBIDDEN_HARNESS_PATHS: tuple[str, ...] = (
    ".agents",
    ".claude",
    ".cursor",
    ".cursorrules",
    ".codex",
    ".opencode",
    ".gemini",
    ".vscode",
    ".zed",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
)


def audit_manifests(strip_manifest: dict, stubs_manifest: dict, findings: list[Finding]) -> None:
    for rel in strip_manifest.get("deletePaths", []):
        if os.path.lexists(REPO_ROOT / rel):
            findings.append(
                Finding(
                    rule="forbidden-path",
                    file=rel,
                    detail=f"Path listed in strip-manifest.json deletePaths still exists: {rel}",
                )
            )

    for rel in FORBIDDEN_HARNESS_PATHS:
        if os.path.lexists(REPO_ROOT / rel):
            findings.append(
                Finding(
                    rule="forbidden-dotfile",
                    file=rel,
                    detail=f"Public repo must not contain agent/IDE scaffolding path: {rel}",
                )
            )

    tracked = _list_repo_files()
    for rel in tracked:
        if not rel:
            continue
        name = Path(rel).name
        if re.match(r"^(?:skills/sync-[^/]+(?:/|$)|[^/]*_sync\.md$)", rel.casefold()):
            findings.append(Finding(rule="forbidden-path", file=rel, detail="Unexpected sync instructions"))
        if rel != "AGENTS.md" and name in ("AGENTS.md", "CLAUDE.md"):
            findings.append(
                Finding(
                    rule="forbidden-nested-agent-doc",
                    file=rel,
                    detail=f"Nested agent instruction file must not be tracked in public repo: {rel}",
                )
            )

    preserve_workflows = set(strip_manifest.get("preserveWorkflows", []))
    workflow_globs = strip_manifest.get("deleteWorkflowGlobs", [])
    workflows_dir = REPO_ROOT / ".github" / "workflows"
    if workflow_globs and workflows_dir.is_dir():
        for child in sorted(workflows_dir.iterdir()):
            rel = child.relative_to(REPO_ROOT).as_posix()
            if rel in preserve_workflows:
                continue
            if any(fnmatch.fnmatch(rel, glob) for glob in workflow_globs):
                findings.append(
                    Finding(
                        rule="forbidden-workflow",
                        file=rel,
                        detail=f"Unapproved workflow matches deleteWorkflowGlobs and is not in preserveWorkflows: {rel}",
                    )
                )

    protected_stubs = stubs_manifest.get("protectedStubs", [])
    if "AGENTS.md" not in protected_stubs:
        findings.append(
            Finding(
                rule="missing-protected-path",
                file="fork-stubs-manifest.json",
                detail="fork-stubs-manifest.json protectedStubs must include root 'AGENTS.md'",
            )
        )

    for section in ("protectedStubs", "preserveUntouched"):
        for rel in stubs_manifest.get(section, []):
            if not (REPO_ROOT / rel).exists():
                findings.append(
                    Finding(
                        rule="missing-protected-path",
                        file=rel,
                        detail=f"Protected fork path listed in fork-stubs-manifest.json ({section}) is missing: {rel}",
                    )
                )

    overrides = stubs_manifest.get("themeOverrides")
    if not isinstance(overrides, list) or not overrides:
        findings.append(Finding("theme-overrides", "fork-stubs-manifest.json", "Missing theme overrides"))
        return
    for entry in overrides:
        if not isinstance(entry, dict) or not all(
            isinstance(entry.get(key), str) and entry[key].strip() for key in ("path", "reason", "scope")
        ):
            findings.append(Finding("theme-overrides", "fork-stubs-manifest.json", "Invalid theme override"))
            continue
        rel = entry["path"]
        if not rel or not (REPO_ROOT / str(rel)).is_file():
            findings.append(
                Finding(
                    rule="missing-theme-override",
                    file=str(rel),
                    detail=f"Theme override path declared in fork-stubs-manifest.json is missing: {rel}",
                )
            )


def _extract_req_names(items: Iterable[object]) -> list[str]:
    names: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        m = REQ_NAME_RE.match(item)
        if m:
            names.append(m.group(1))
    return names


def audit_python_deps(strip_manifest: dict, findings: list[Finding]) -> None:
    projects = {"pyproject.toml", "pm/pyproject.toml"}
    projects.update(f for f in _list_repo_files() if f.endswith("/pyproject.toml"))
    for rel in sorted(projects):
        audit_python_project(REPO_ROOT / rel, strip_manifest, findings)


def audit_python_project(pyproject_path: Path, strip_manifest: dict, findings: list[Finding]) -> None:
    rel = pyproject_path.relative_to(REPO_ROOT).as_posix()
    lock = pyproject_path.with_name("uv.lock")
    lock_rel = lock.relative_to(REPO_ROOT).as_posix()
    banned_py = {normalize_py_pkg(d) for d in strip_manifest["bannedDependencies"]["python"]}
    vendored_overrides: dict[str, str] = strip_manifest.get("vendoredOverrides", {}) if rel == "pyproject.toml" else {}

    if not pyproject_path.is_file():
        findings.append(Finding(rule="missing-file", file=rel, detail="pyproject.toml is missing."))
        return

    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = pyproject.get("project", {})

    def check_dep_list(items: Iterable[object], section_label: str) -> None:
        for raw_name in _extract_req_names(items):
            norm = normalize_py_pkg(raw_name)
            if norm not in banned_py:
                continue
            findings.append(
                Finding(
                    rule="banned-python-dep",
                    file=rel,
                    detail=f'Banned Python dependency "{raw_name}" found in {section_label}',
                )
            )

    check_dep_list(project.get("dependencies", []), "[project].dependencies")
    for extra_name, extra_deps in (project.get("optional-dependencies") or {}).items():
        check_dep_list(extra_deps, f"[project.optional-dependencies].{extra_name}")
    for group_name, group_deps in (pyproject.get("dependency-groups") or {}).items():
        check_dep_list(group_deps, f"[dependency-groups].{group_name}")
    check_dep_list((pyproject.get("build-system") or {}).get("requires", []), "[build-system].requires")
    check_dep_list(
        ((pyproject.get("tool") or {}).get("uv") or {}).get("override-dependencies", []),
        "[tool.uv].override-dependencies",
    )

    uv_sources = ((pyproject.get("tool") or {}).get("uv") or {}).get("sources") or {}
    for pkg_name, expected_path in vendored_overrides.items():
        src = uv_sources.get(pkg_name)
        actual_path = src.get("path") if isinstance(src, dict) else None
        if actual_path != expected_path:
            findings.append(
                Finding(
                    rule="vendored-override-mismatch",
                    file=rel,
                    detail=(
                        f'[tool.uv.sources]."{pkg_name}" must point to "{expected_path}", '
                        f'found "{actual_path}"'
                    ),
                )
            )

    if not lock.is_file():
        if rel not in {"pyproject.toml", "pm/pyproject.toml"}:
            return  # Vendored packages resolve through the root workspace lock.
        findings.append(Finding(rule="missing-file", file=lock_rel, detail="uv.lock is missing."))
        return

    uv_lock = tomllib.loads(lock.read_text(encoding="utf-8"))
    packages = uv_lock.get("package")
    if not isinstance(packages, list) or not packages:
        findings.append(Finding("invalid-lock", lock_rel, "No locked packages"))
        return
    seen_vendored: dict[str, set[str]] = {normalize_py_pkg(k): set() for k in vendored_overrides}
    for pkg in packages:
        name = pkg.get("name") if isinstance(pkg, dict) else None
        if not isinstance(name, str) or not name.strip():
            findings.append(Finding("invalid-lock", lock_rel, "Locked package lacks a name"))
            continue
        norm = normalize_py_pkg(name)
        if norm in banned_py:
            findings.append(
                Finding(
                    rule="banned-python-dep-in-lock",
                    file=lock_rel,
                    detail=f'Banned Python package "{name}" ({pkg.get("version", "?")}) resolved in uv.lock',
                )
            )
        if norm in seen_vendored:
            source = pkg.get("source")
            actual = None
            if isinstance(source, dict):
                actual = source.get("editable") or source.get("directory") or source.get("registry")
            seen_vendored[norm].add(str(actual))

    for pkg_name, expected_path in vendored_overrides.items():
        norm = normalize_py_pkg(pkg_name)
        actual_sources = seen_vendored.get(norm, set())
        if not actual_sources or actual_sources != {expected_path}:
            findings.append(
                Finding(
                    rule="vendored-override-mismatch-lock",
                    file=lock_rel,
                    detail=(
                        f'uv.lock package "{pkg_name}" must resolve exclusively from "{expected_path}", '
                        f"found {sorted(actual_sources)}"
                    ),
                )
            )


def audit_js_deps(strip_manifest: dict, findings: list[Finding]) -> None:
    rules = strip_manifest["bannedDependencies"]
    banned_js = set(rules.get("js") or rules["javascript"])
    manifests = {(Path(root) / "package.json").as_posix() for root in JS_WORKSPACES}
    manifests.update(path for path in _list_repo_files() if path.endswith("/package.json"))
    for rel in sorted(manifests):
        pkg_path = REPO_ROOT / rel
        if not pkg_path.is_file():
            findings.append(Finding("missing-file", rel, "Missing workspace package manifest"))
            continue
        parsed = json.loads(pkg_path.read_text(encoding="utf-8"))
        for section in ("dependencies", "optionalDependencies", "peerDependencies", "devDependencies"):
            deps = parsed.get(section, {})
            if not isinstance(deps, dict):
                findings.append(Finding("invalid-package", rel, f"Malformed {section}"))
                continue
            for name, spec in deps.items():
                alias = re.match(r"npm:((?:@[^/]+/)?[^@]+)", str(spec))
                if name in banned_js or (alias and alias[1] in banned_js):
                    findings.append(Finding("banned-js-dep", rel, f"Disallowed JS dependency in {section}: {name}"))

    pnpm_lock = REPO_ROOT / "pnpm-lock.yaml"
    if not pnpm_lock.is_file():
        findings.append(Finding("missing-file", pnpm_lock.name, "Missing pnpm lockfile"))
        return
    content = pnpm_lock.read_text(encoding="utf-8")
    # pnpm 9-format lockfiles contain top-level mappings of projects and resolutions.
    sections: dict[str, set[str]] = {}
    section = ""
    for line in content.splitlines():
        if line and not line.startswith((" ", "#")):
            section = line.partition(":")[0]
        if line.startswith("  ") and not line.startswith("   "):
            key = line[2:].partition(":")[0].strip("'\"")
            sections.setdefault(section, set()).add(key)
    if not re.search(r"""^lockfileVersion:\s*['"]?9\.0['"]?\s*$""", content, re.M):
        findings.append(Finding("invalid-lock", pnpm_lock.name, "Expected pnpm lockfile format 9"))
    if not set(JS_WORKSPACES).issubset(sections.get("importers", set())):
        findings.append(Finding("invalid-lock", pnpm_lock.name, "Missing locked workspace importers"))
    for section in ("packages", "snapshots"):
        if not sections.get(section):
            findings.append(Finding("invalid-lock", pnpm_lock.name, f"Missing {section} in pnpm lockfile"))
    for dep in sorted(banned_js):
        if re.search(rf"""^  ['"]?{re.escape(dep)}@""", content, re.M):
            findings.append(Finding("banned-js-dep-in-lock", pnpm_lock.name, f"Disallowed resolution: {dep}"))


def _list_repo_files() -> list[str]:
    out = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT, text=True, encoding="utf-8",
    )
    files = sorted(set(filter(None, out.split("\0"))))
    if not files:
        raise ValueError("No repository files to audit")
    return [rel for rel in files if os.path.lexists(REPO_ROOT / rel)]


def _audit_unicode(rel: str, text: str, findings: list[Finding]) -> None:
    if text.isascii() or not DANGEROUS_UNICODE_RE.search(text):
        return
    for lineno, line in enumerate(text.splitlines(), start=1):
        controls = DANGEROUS_UNICODE_RE.findall(RGI_SUBDIVISION_FLAG_RE.sub("", line))
        if controls:
            codes = ", ".join(sorted({f"U+{ord(ch):04X}" for ch in controls}))
            findings.append(Finding("trojan-source-unicode", rel, f"Disallowed Unicode controls: {codes}", lineno))


FRONTEND_SOURCES = (
    "ui-tui/src/", "web/src/", "apps/shared/src/", "packages/browser-harness-gnull/",
    "macos/", "agent/prompt_builder.py", "plugins/kanban/dashboard/dist/",
)
CLI_SOURCES = (
    "hermes_cli/", "cli.py", "agent/", "acp_adapter/", "tui_gateway/", "plugins/platforms/",
    "tools/", "gateway/", "SOUL.md", "docker/SOUL.md", "locales/", "skills/",
)
PRODUCT_NAME = re.compile(r"\bHermes Agent\b", re.I)
UPSTREAM_SURFACE_BRAND = re.compile(
    r"\b(?:Nous Research|Nous Portal|Nous account|Nous sign-in|Nous balance|Nous subscription|Private Nous uploads|Hermes Kanban)\b"
    r"|hermesagent\.com|command -v hermes|hermes-docs-venv|`hermes (?:webapp|doctor)\b|--nous\b",
    re.I,
)
SKILL_PRODUCT_NAME = re.compile(r"\bHermes\b")


def _docstring_lines(text: str) -> set[int]:
    docs = set()
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if ast.get_docstring(node) is not None:
            first = node.body[0]
            docs.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return docs


def _audit_branding(rel: str, text: str, findings: list[Finding], *, frontend: bool) -> None:
    is_skill = rel.startswith("skills/")
    if not (
        PRODUCT_NAME.search(text)
        or UPSTREAM_SURFACE_BRAND.search(text)
        or (is_skill and SKILL_PRODUCT_NAME.search(text))
        or "BROWSER_USE_API_KEY" in text
    ):
        return
    docs = _docstring_lines(text) if rel.endswith(".py") and not frontend else set()
    is_code_file = rel.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".py"))
    is_markdown = rel.endswith(".md")
    is_generated_contract = rel.startswith("apps/shared/src/gateway-contract.")
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        if lineno in docs or (not frontend and not is_markdown and stripped.startswith("#")):
            continue
        # A legacy author value rejected by the metadata linter is input, not display text.
        if rel == "tools/skill_linter.py" and stripped.startswith("if author and author.strip().lower() in ("):
            continue
        # Hidden argparse.SUPPRESS compatibility flag in debug subcommand.
        if rel == "hermes_cli/subcommands/debug.py" and "argparse.SUPPRESS" in line:
            continue
        is_comment = is_code_file and stripped.startswith(("//", "/*", "*", "#"))
        if PRODUCT_NAME.search(line) and not (is_skill and is_comment):
            findings.append(Finding("upstream-brand-leak", rel, "Upstream branding in product text", lineno))
        elif is_skill and SKILL_PRODUCT_NAME.search(line) and not is_comment:
            findings.append(Finding("upstream-brand-leak", rel, "Upstream branding in bundled skill", lineno))
        elif frontend and "BROWSER_USE_API_KEY" in line:
            findings.append(Finding("upstream-brand-leak", rel, "Upstream branding in product text", lineno))
        elif (
            UPSTREAM_SURFACE_BRAND.search(line)
            and not is_comment
            and not is_generated_contract
            and (
                frontend
                or "Nous Portal" in line
                or "`hermes " in line
                or "command -v hermes" in line
                or "hermes-docs-venv" in line
                or rel.startswith(("hermes_cli/subcommands/", "locales/", "skills/"))
            )
        ):
            findings.append(Finding("upstream-brand-leak", rel, "Upstream branding in user-facing surface", lineno))


def audit_source_files(
    banned_domains: list[str],
    banned_domain_specs: list[tuple[re.Pattern[str], str]],
    findings: list[Finding],
) -> int:
    banned_domains_lower = tuple(d.lower() for d in banned_domains)
    personal_needles = ("/users/", "/home/", "c:\\users\\")

    scanned = 0
    for rel in _list_repo_files():
        full = REPO_ROOT / rel
        if full.suffix.lower() in BINARY_SUFFIXES:
            continue
        if full.is_symlink():
            findings.append(Finding("unexpected-link", rel, "Source must be local to this tree"))
            continue
        content = full.read_text(encoding="utf-8")
        _audit_unicode(rel, content, findings)
        if is_test_or_fixture_path(rel):
            continue
        scanned += 1
        if rel.startswith(FRONTEND_SOURCES + CLI_SOURCES) and full.name not in {"LICENSE", "NOTICE"}:
            _audit_branding(rel, content, findings, frontend=rel.startswith(FRONTEND_SOURCES))
        lower = content.lower()
        active = []
        if rel not in DOMAIN_ALLOWLIST_FILES and full.name not in {"LICENSE", "NOTICE"}:
            active.extend(("banned-domain", *spec) for needle, spec in zip(banned_domains_lower, banned_domain_specs)
                          if needle in lower)
        if rel not in PERSONAL_CHECK_ALLOWLIST_FILES and any(needle in lower for needle in personal_needles):
            active.extend(("personal-leakage", *spec) for spec in PERSONAL_LEAKAGE_PATTERNS)
        if active:
            for lineno, line in enumerate(content.splitlines(), start=1):
                for rule, pat, label in active:
                    if pat.search(line):
                        findings.append(Finding(rule, rel, label, lineno))
    return scanned


class _WebAssets(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: set[str] = set()
        self.styles: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if tag == "script" and (src := fields.get("src")):
            self.scripts.add(src)
        if tag == "link" and fields.get("rel") == "stylesheet" and (href := fields.get("href")):
            self.styles.add(href)


def _require_dist(path: Path, findings: list[Finding], *, executable: bool = False) -> bool:
    if (path.is_symlink() or not path.is_file() or path.stat().st_size == 0
            or (executable and not os.access(path, os.X_OK))):
        findings.append(Finding("missing-compiled-dist", path.relative_to(REPO_ROOT).as_posix(),
                                "Expected a nonempty build product. Run just build first."))
        return False
    return True


def _validate_web_build(root: Path, findings: list[Finding]) -> None:
    index = root / "index.html"
    if not _require_dist(index, findings):
        return
    assets = _WebAssets()
    assets.feed(index.read_text(encoding="utf-8"))
    assets.close()
    if not assets.scripts or not assets.styles:
        findings.append(Finding("missing-compiled-dist", index.relative_to(REPO_ROOT).as_posix(),
                                "Expected script and stylesheet references in dashboard index"))
    for ref in sorted(assets.scripts | assets.styles):
        path = root / ref.lstrip("/")
        if not path.resolve().is_relative_to(root.resolve()) or ref.startswith("//"):
            findings.append(Finding("invalid-web-asset", index.relative_to(REPO_ROOT).as_posix(),
                                    "Expected assets inside the dashboard bundle"))
        else:
            _require_dist(path, findings)


def _validate_native_build(contents: Path, findings: list[Finding]) -> None:
    _require_dist(contents / "MacOS/hgnull-app", findings, executable=True)
    _require_dist(contents / "Helpers/hgnull", findings, executable=True)
    info = contents / "Info.plist"
    if _require_dist(info, findings):
        plist = plistlib.loads(info.read_bytes())
        expected = {"CFBundleExecutable": "hgnull-app", "CFBundleDisplayName": "hgnull", "CFBundleName": "hgnull"}
        if any(plist.get(k) != v for k, v in expected.items()):
            findings.append(Finding("native-identity", info.relative_to(REPO_ROOT).as_posix(),
                                    "Unexpected app name or executable"))
        if not str(plist.get("NSHumanReadableCopyright") or "").strip():
            findings.append(Finding("native-copyright", info.relative_to(REPO_ROOT).as_posix(),
                                    "Info.plist missing NSHumanReadableCopyright"))


def _walk_dist(root: Path) -> Iterable[Path]:
    def fail(error: OSError) -> None:
        raise error

    if not root.exists():
        return
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Expected a local build directory at {root.relative_to(REPO_ROOT)}")
    for folder, dirs, names in os.walk(root, onerror=fail):
        for name in dirs + names:
            path = Path(folder) / name
            if path.is_symlink():
                raise ValueError(f"Unexpected link at {path.relative_to(REPO_ROOT)}")
        for name in names:
            yield Path(folder) / name


def audit_compiled_dist(
    banned_domains: list[str],
    banned_domain_specs: list[tuple[re.Pattern[str], str]],
    allow_missing_dist: bool,
    findings: list[Finding],
) -> int:
    web = REPO_ROOT / "hermes_cli/web_dist"
    tui = REPO_ROOT / "ui-tui/dist"
    desktop = REPO_ROOT / "dist/hgnull.app/Contents"
    if not allow_missing_dist:
        _validate_web_build(web, findings)
        _require_dist(tui / "entry.js", findings)
        if sys.platform == "darwin" or desktop.exists():
            _validate_native_build(desktop, findings)

    needles = [d.lower() for d in banned_domains]
    count = 0
    for root in (web, tui, REPO_ROOT / "web/dist", REPO_ROOT / "dist"):
        for full in _walk_dist(root):
            rel = full.relative_to(REPO_ROOT).as_posix()
            raw = full.read_bytes()
            # Preserve ASCII hostnames inside executable and asset data.
            binary = full.suffix in BINARY_SUFFIXES or b"\0" in raw
            content = raw.decode("latin-1" if binary else "utf-8")
            if not binary:
                _audit_unicode(rel, content, findings)
                if full.suffix in {".js", ".mjs", ".cjs"} and "Could not resolve \"" in content:
                    findings.append(
                        Finding(
                            "unresolved-bundle-import",
                            rel,
                            "Compiled JS bundle contains an unresolved module import error ('Could not resolve \"...\"')",
                        )
                    )
            is_legal_notice = full.name in {"LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.txt", "JAVASCRIPT_LICENSES.txt"} or full.name.endswith("-OFL.txt")
            if not is_legal_notice:
                _audit_branding(rel, content, findings, frontend=True)
                lower = content.lower()
                for needle, (pat, label) in zip(needles, banned_domain_specs):
                    if needle in lower and pat.search(content):
                        findings.append(Finding("banned-domain-in-dist", rel, label))
            count += 1
    return count


MONOCHROME_AUDIT_FILES: tuple[str, ...] = (
    "hermes_cli/monochrome_canvas.py",
    "hermes_cli/skin_engine.py",
    "web/src/index.css",
    "web/src/themes/presets.ts",
    "web/src/themes/context.tsx",
    "web/src/components/LaunchLinkRequired.tsx",
    "apps/shared/src/theme-presets.ts",
    "ui-tui/src/theme.ts",
    "ui-tui/src/entry.tsx",
    "hermes_cli/web_server_dashboard.py",
    "macos/main.m",
    "macos/resources/hgnull.svg",
    "macos/resources/hgnull.icon/Assets/hgnull.svg",
    "tui_gateway/change_watcher.py",
    "apps/shared/src/skin.ts",
    "ui-tui/src/app/createGatewayEventHandler.ts",
    "ui-tui/src/lib/terminalModes.ts",
    "ui-tui/src/lib/themeBoot.ts",
    "ui-tui/packages/hgnull-ink/src/monochrome.ts",
    "ui-tui/packages/hgnull-ink/src/colorize.ts",
    "ui-tui/packages/hgnull-ink/src/screen.ts",
)

COLOR_RE = re.compile(
    r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})\b"
    r"|\b(?:rgba?|hsla?|oklch|lch|oklab|lab)\(\s*[+\-\d.][\d.,e%+\-/\s]*\)",
    re.I,
)


def _is_chromatic(token: str) -> bool:
    """Compare color channels in a literal, independently of opacity."""
    if token.startswith("#"):
        width = 1 if len(token) <= 5 else 2
        return len({token[i:i + width].lower() for i in range(1, 3 * width + 1, width)}) > 1
    model, _, args = token.lower().partition("(")
    values = re.split(r"[\s,]+", args[:-1].split("/")[0].strip())
    if len(values) < 3:
        return True
    if model.startswith("rgb"):
        def channel(value: str) -> float:
            return float(value[:-1]) * 255 / 100 if value.endswith("%") else float(value)
        return len({channel(value) for value in values[:3]}) > 1
    if model.endswith("lab"):
        return any(float(value.rstrip("%")) != 0 for value in values[1:3])
    return float(values[1].rstrip("%")) != 0


TS_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


def _strip_comments_for_monochrome(rel: str, text: str) -> list[tuple[int, str]]:
    """Return line numbers and code for color checks."""
    if rel.endswith(".py"):
        docs = _docstring_lines(text)
        out: list[tuple[int, str]] = []
        for idx, line in enumerate(text.splitlines(), start=1):
            stripped = line.lstrip()
            if idx in docs or stripped.startswith("#"):
                continue
            out.append((idx, line))
        return out
    # TypeScript / JS: blank out block comments while preserving line numbers.
    cleaned = TS_BLOCK_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    out = []
    for idx, line in enumerate(cleaned.splitlines(), start=1):
        # Strip // line comments outside string literals (simple, safe for palette files).
        code = re.sub(r"(?<!:)//.*$", "", line)
        out.append((idx, code))
    return out


def _monochrome_scope_text(rel: str, text: str) -> str:
    """Restrict preset-table scanning to the canonical default monochrome theme blocks."""
    if rel == "web/src/themes/presets.ts":
        marker = "export const midnightTheme"
        idx = text.find(marker)
        return text[:idx] if idx != -1 else text
    if rel == "apps/shared/src/theme-presets.ts":
        marker = "export const THEME_PRESET_PALETTES"
        idx = text.find(marker)
        return text[:idx] if idx != -1 else text
    if rel == "hermes_cli/skin_engine.py":
        marker = "# Distinct switchable non-default skins"
        idx = text.find(marker)
        return text[:idx] if idx != -1 else text
    if rel == "ui-tui/src/theme.ts":
        marker = "// Distinct switchable non-default skin diff palettes"
        idx = text.find(marker)
        return text[:idx] if idx != -1 else text
    return text


def audit_monochrome_surfaces(findings: list[Finding]) -> None:
    """Enforce R == G == B (0% chromatic hue) across canonical monochrome theme surfaces."""
    for rel in MONOCHROME_AUDIT_FILES:
        full = REPO_ROOT / rel
        if not full.is_file():
            findings.append(
                Finding(
                    rule="monochrome-missing",
                    file=rel,
                    detail=f"Canonical monochrome theme file is missing: {rel}",
                )
            )
            continue
        text = full.read_text(encoding="utf-8")
        scope_lines = len(_monochrome_scope_text(rel, text).splitlines())
        for lineno, code_line in _strip_comments_for_monochrome(rel, text):
            if lineno > scope_lines:
                break
            for match in COLOR_RE.finditer(code_line):
                if _is_chromatic(match[0]):
                    findings.append(Finding("monochrome-hue-leak", rel,
                                            f"Non-neutral color {match[0]} in default theme", lineno))
    for rel in ("web/src/App.tsx", "web/src/themes/context.tsx"):
        full = REPO_ROOT / rel
        if not full.is_file():
            findings.append(Finding("monochrome-missing", rel, "Missing theme host"))
            continue
        text = full.read_text(encoding="utf-8")
        # A custom selection color is valid only on an alternate theme.
        active = re.sub(r"!isMonochromeTheme\(theme\.name\)\s*&&\s*<SelectionSwitcher\s*/>", "", text)
        if "<SelectionSwitcher" in active:
            findings.append(Finding("monochrome-hue-leak", rel, "Selection control is active on the default theme"))
    dash_py = REPO_ROOT / "hermes_cli/web_server_dashboard.py"
    if dash_py.is_file():
        dash_text = dash_py.read_text(encoding="utf-8")
        if "hgnull Teal" in dash_text or '"nous-blue"' in dash_text:
            findings.append(
                Finding(
                    rule="monochrome-branding",
                    file="hermes_cli/web_server_dashboard.py",
                    detail="Dashboard themes must not define legacy 'nous-blue' / 'hgnull Teal' theme entries",
                )
            )
    presets_ts = REPO_ROOT / "web/src/themes/presets.ts"
    if presets_ts.is_file() and '"nous-blue"' in presets_ts.read_text(encoding="utf-8"):
        findings.append(
            Finding(
                rule="monochrome-branding",
                file="web/src/themes/presets.ts",
                detail="presets.ts must not retain removed 'nous-blue' theme entry",
            )
        )


def audit_gnull_contract(findings: list[Finding]) -> None:
    contract_path = REPO_ROOT / "gnull-contract.json"
    if not contract_path.is_file():
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="Missing gnull-contract.json"))
        return
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    if contract.get("schemaVersion") != 2:
        findings.append(
            Finding(
                rule="gnull-contract",
                file="gnull-contract.json",
                detail=f"gnull-contract.json schemaVersion must be 2, found {contract.get('schemaVersion')!r}",
            )
        )
    required_keys = {
        "schemaVersion",
        "name",
        "envPrefix",
        "upstreamRepo",
        "upstreamUrl",
        "baselineTag",
        "baselineCommit",
        "stack",
        "distributionPolicy",
        "refPolicy",
        "securityModules",
        "commands",
    }
    missing_keys = sorted(required_keys - set(contract.keys()))
    if missing_keys:
        findings.append(
            Finding(
                rule="gnull-contract",
                file="gnull-contract.json",
                detail=f"Missing required fields in gnull-contract.json: {', '.join(missing_keys)}",
            )
        )
    allowed_keys = required_keys | {"$schema", "tagFormat", "historyMode"}
    extra_keys = sorted(set(contract.keys()) - allowed_keys)
    if extra_keys:
        findings.append(
            Finding(
                rule="gnull-contract",
                file="gnull-contract.json",
                detail=f"Unexpected fields in gnull-contract.json: {', '.join(extra_keys)}",
            )
        )
    if not isinstance(contract.get("name"), str) or not re.match(r"^[a-z0-9-]+$", contract["name"]):
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="Invalid contract name"))
    if not isinstance(contract.get("envPrefix"), str) or not re.match(r"^[A-Z0-9_]+$", contract["envPrefix"]):
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="Invalid envPrefix"))
    if not isinstance(contract.get("baselineCommit"), str) or not re.match(r"^[0-9a-f]{40}$", contract["baselineCommit"]):
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="Invalid baselineCommit SHA"))
    cmds = contract.get("commands")
    required_cmds = {"install", "build", "auditPrivacy", "testEgress", "syncUpstream", "check"}
    if not isinstance(cmds, dict) or not required_cmds.issubset(cmds.keys()):
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="commands missing required recipes"))
    if contract.get("distributionPolicy") != "source-only":
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="distributionPolicy must be source-only"))
    modules = contract.get("securityModules")
    if not isinstance(modules, list) or not modules:
        findings.append(Finding(rule="gnull-contract", file="gnull-contract.json", detail="securityModules must be a non-empty list"))
    else:
        for mod in modules:
            if not isinstance(mod, str) or not (REPO_ROOT / mod).is_file():
                findings.append(
                    Finding(
                        rule="missing-security-module",
                        file=str(mod),
                        detail=f"Security module declared in gnull-contract.json is missing on disk: {mod}",
                    )
                )
    if (REPO_ROOT / ".github/workflows/release.yml").exists():
        findings.append(Finding(rule="source-only", file=".github/workflows/release.yml", detail="Source-only policy forbids release.yml"))


SPDX_MIT_BODY = (
    'Permission is hereby granted, free of charge, to any person obtaining a copy '
    'of this software and associated documentation files (the "Software"), to deal '
    'in the Software without restriction, including without limitation the rights '
    'to use, copy, modify, merge, publish, distribute, sublicense, and/or sell '
    'copies of the Software, and to permit persons to whom the Software is '
    'furnished to do so, subject to the following conditions: '
    'The above copyright notice and this permission notice shall be included in all '
    'copies or substantial portions of the Software. '
    'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR '
    'IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, '
    'FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE '
    'AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER '
    'LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, '
    'OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE '
    'SOFTWARE.'
)

PROVENANCE_BAN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("inline-base64-sourcemap", re.compile(r"sourceMappingURL=data:application/json;[^ \t\r\n]*base64,")),
    ("internal-slack-url", re.compile(r"https?://anthropic\.slack\.com/", re.IGNORECASE)),
    (
        "internal-slack-archive",
        re.compile(
            r"https?://(?!acme\.|example\.|test\.|workspace\.|myteam\.|team\.)[a-z0-9-]+\.slack\.com/archives/",
            re.IGNORECASE,
        ),
    ),
    (
        "banned-env-marker",
        re.compile(r"\bCLAUDE_CODE_(?!OAUTH_TOKEN\b|DISABLE_NONESSENTIAL_TRAFFIC\b)[A-Z0-9_]+\b"),
    ),
    ("banned-provenance-ref", re.compile(r"(?:ported from|See)\s+free-code(?:/|\s)", re.IGNORECASE)),
    ("banned-portal-client-id", re.compile(r'(?:ANON_CLIENT_ID\s*=\s*"nas-anonymous"|BOOTSTRAP_CLIENT_ID\s*=\s*"hermes-cli-vps"|CLIENT_ID\s*=\s*"hermes-cli")')),
)

PROVENANCE_SCAN_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".css", ".html"}
PINNED_BINARY_EXTS = {
    ".heic", ".heif",
    ".wasm", ".node", ".so", ".dylib", ".dll", ".exe", ".pdf",
    ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".wav", ".mp4",
    ".ogg", ".tflite",
}
FONT_EXTS = {".woff", ".woff2", ".ttf", ".otf"}
FORBIDDEN_TAINTED_PATHS: tuple[str, ...] = (
    "ui-tui/packages/hermes-ink",
    "optional-skills/security/unbroker",
    "optional-skills/research/darwinian-evolver",
    "optional-skills/creative/baoyu-comic",
    "skills/index-cache/lobehub_index.json",
    "speech/synthesis/neutts_samples",
)
TIER3_PACKAGE_LICENSE_RE = re.compile(r"\b(?:AGPL|GPL|SSPL|BUSL|BSL-1\.1|PolyForm|CC-BY-NC|UNLICENSED)\b", re.IGNORECASE)
OAUTH_PLACEHOLDER_VALUES = frozenset({"", "disabled"})
OAUTH_JS_DIRECT_ASSIGN_RE = re.compile(
    r"""^\s*(?:export\s+)?(?:const|let|var)\s+[A-Z][A-Z0-9_]*_CLIENT_ID\s*=\s*["']([^"']+)["']"""
)


LICENSE_PREAMBLE_COPY_RE = re.compile(r"^Copyright (?:\(c\) )?\d{4}(?:-\d{4})? .+$")
OAUTH_GOOGLE_ID_RE = re.compile(r"\b[0-9]{6,}-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com\b")
OAUTH_GOOGLE_SECRET_RE = re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{8,}\b")
OAUTH_DIRECT_ASSIGN_RE = re.compile(r"""^\s*[A-Z][A-Z0-9_]*_CLIENT_ID\s*=\s*["']([^"']+)["']""")
OAUTH_ENV_DEFAULT_RE = re.compile(
    r"""^\s*[A-Z][A-Z0-9_]*_CLIENT_ID\s*=\s*os\.(?:environ\.get|getenv)\(\s*["'][^"']+["']\s*,\s*["']([^"']+)["']\s*\)"""
)


def audit_license_and_provenance(
    strip_manifest: dict,
    allow_missing_dist: bool,
    findings: list[Finding],
) -> None:
    # Canonical SPDX MIT root LICENSE (strict preamble + verbatim SPDX body)
    lic_path = REPO_ROOT / "LICENSE"
    if not lic_path.is_file():
        findings.append(Finding("license-hygiene", "LICENSE", "Missing root LICENSE file"))
    else:
        lines = lic_path.read_text(encoding="utf-8").splitlines()
        body_start = next((i for i, ln in enumerate(lines) if ln.strip().startswith("Permission is hereby granted")), None)
        if body_start is None:
            findings.append(Finding("license-hygiene", "LICENSE", "Root LICENSE missing MIT permission body"))
        else:
            preamble = lines[:body_start]
            has_copy = False
            for idx, ln in enumerate(preamble):
                s = ln.strip()
                if not s or s in {"MIT License", "The MIT License (MIT)"}:
                    continue
                if LICENSE_PREAMBLE_COPY_RE.match(s):
                    has_copy = True
                    continue
                findings.append(
                    Finding(
                        "license-hygiene",
                        "LICENSE",
                        f"Unexpected non-SPDX preamble text in root LICENSE: {s[:80]}",
                        idx + 1,
                    )
                )
            if not has_copy:
                findings.append(Finding("license-hygiene", "LICENSE", "Root LICENSE missing Copyright line in preamble"))
            norm = " ".join(" ".join(lines[body_start:]).split())
            if norm != SPDX_MIT_BODY:
                findings.append(Finding("license-hygiene", "LICENSE", "Root LICENSE deviates from canonical SPDX MIT text"))

    for req_doc in ("NOTICE", "THIRD_PARTY_LICENSES.txt"):
        doc_path = REPO_ROOT / req_doc
        if not doc_path.is_file() or doc_path.stat().st_size < 100:
            findings.append(Finding("license-hygiene", req_doc, f"Missing or empty {req_doc}"))

    for tainted in FORBIDDEN_TAINTED_PATHS:
        if os.path.lexists(REPO_ROOT / tainted):
            findings.append(Finding("banned-tainted-path", tainted, f"Forbidden non-OSI or tainted path must not exist: {tainted}"))

    tracked_files = _list_repo_files()

    # Auto-discover all vendor directories and enforce registration + LICENSE* presence.
    allowed_vendor_dirs = set(strip_manifest.get("allowedVendorDirs", []))
    discovered_vendor_dirs: set[str] = set()
    for rel in tracked_files:
        parts = Path(rel).parts
        for idx, seg in enumerate(parts[:-1]):
            if seg in {"vendor", "third_party", "deps"} and idx + 1 < len(parts) - 1:
                discovered_vendor_dirs.add(Path(*parts[: idx + 2]).as_posix())
        if len(parts) >= 3 and parts[0] == "packages" and (parts[1].startswith("browser-harness-") or parts[1].endswith("-ink")):
            discovered_vendor_dirs.add(Path(parts[0], parts[1]).as_posix())
        if len(parts) >= 4 and parts[0] == "ui-tui" and parts[1] == "packages":
            discovered_vendor_dirs.add(Path(parts[0], parts[1], parts[2]).as_posix())

    for vdir in sorted(discovered_vendor_dirs - allowed_vendor_dirs):
        findings.append(Finding("unregistered-vendor-dir", vdir, f"Vendored directory not registered in strip-manifest.json allowedVendorDirs: {vdir}"))

    for vdir in sorted(allowed_vendor_dirs | discovered_vendor_dirs):
        vp = REPO_ROOT / vdir
        if not vp.is_dir():
            findings.append(Finding("missing-vendor-dir", vdir, f"Declared vendor directory missing: {vdir}"))
            continue
        has_lic = any(c.is_file() and c.name.upper().startswith(("LICENSE", "COPYING")) for c in vp.iterdir())
        if not has_lic:
            findings.append(Finding("missing-vendor-license", vdir, f"Vendored directory missing LICENSE/COPYING file: {vdir}"))

    # Enforce private: true on every package.json & reject Tier-3 licenses.
    for rel in tracked_files:
        if Path(rel).name != "package.json":
            continue
        pkg_fp = REPO_ROOT / rel
        if not pkg_fp.is_file():
            continue
        try:
            pkg_obj = json.loads(pkg_fp.read_text(encoding="utf-8"))
        except Exception as exc:
            findings.append(Finding("invalid-package", rel, f"Invalid JSON in package.json: {exc}"))
            continue
        pkg_name = str(pkg_obj.get("name") or "")
        if pkg_obj.get("private") is not True:
            findings.append(
                Finding(
                    "non-private-upstream-package",
                    rel,
                    f'Workspace package "{pkg_name}" must set "private": true',
                )
            )
        pkg_lic = pkg_obj.get("license")
        if isinstance(pkg_lic, str) and TIER3_PACKAGE_LICENSE_RE.search(pkg_lic):
            findings.append(Finding("tier3-package-license", rel, f"Disallowed package license: {pkg_lic}"))

    # Verify all tracked binaries/fonts/media against pinnedBinaryDigests + font OFL adjacency.
    pinned_digests = strip_manifest.get("pinnedBinaryDigests")
    if not isinstance(pinned_digests, dict):
        pinned_digests = {}
    for rel in tracked_files:
        ext = Path(rel).suffix.lower()
        if ext not in PINNED_BINARY_EXTS:
            continue
        fp = REPO_ROOT / rel
        if not fp.is_file():
            continue
        expected_sha = pinned_digests.get(rel)
        if not isinstance(expected_sha, str) or not expected_sha:
            findings.append(Finding("unpinned-binary", rel, f"Tracked binary/font/media missing from pinnedBinaryDigests: {rel}"))
        else:
            actual_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                findings.append(
                    Finding(
                        "binary-digest-mismatch",
                        rel,
                        f"SHA-256 mismatch for {rel}: expected {expected_sha[:12]}, got {actual_sha[:12]}",
                    )
                )
        if ext in FONT_EXTS:
            parent = fp.parent
            has_ofl = any(
                c.is_file() and (c.name.upper().endswith("OFL.TXT") or c.name.upper().startswith("LICENSE"))
                for c in parent.iterdir()
            )
            if not has_ofl:
                findings.append(Finding("missing-font-license", rel, f"Checked-in font missing adjacent *-OFL.txt or LICENSE: {rel}"))

    ofl_src = REPO_ROOT / "web/public/fonts-terminal/JetBrainsMono-OFL.txt"
    if not ofl_src.is_file() or ofl_src.stat().st_size == 0:
        findings.append(Finding("missing-font-license", "web/public/fonts-terminal/JetBrainsMono-OFL.txt", "Missing SIL OFL 1.1 license beside JetBrains Mono fonts"))

    css_idx = REPO_ROOT / "web/src/index.css"
    if css_idx.is_file():
        css_txt = css_idx.read_text(encoding="utf-8")
        if "JetBrains Mono" in css_txt and "Apache-2.0" in css_txt:
            findings.append(Finding("font-license-mismatch", "web/src/index.css", "JetBrains Mono is SIL OFL 1.1, not Apache-2.0"))

    runtime_table = REPO_ROOT / "pm/termux_runtime_libs.json"
    if runtime_table.is_file():
        table = json.loads(runtime_table.read_text(encoding="utf-8"))
        if table.get("libs") != {} or table.get("licenses") is not None:
            findings.append(Finding("banned-tool-pin", "pm/termux_runtime_libs.json",
                                    "Android runtime packages must be supplied separately"))
    pm_lock = REPO_ROOT / "pm/lock.json"
    if pm_lock.is_file():
        pm_txt = pm_lock.read_text(encoding="utf-8")
        packages = json.loads(pm_txt)["packages"]
        if re.search(
            r"-gpl-\d|ffmpeg\.martin-riedl\.de|PortableGit|bitwarden/sdk-sm|cudart-|electron-builder-binaries"
            r"|Microsoft\.VC[^/\s]*\.Redist\.|libgomp1[_-]|\.(?:deb|rpm|vsix)(?:[?#\"\s]|$)",
            json.dumps(packages), re.IGNORECASE,
        ):
            findings.append(
                Finding(
                    "banned-tool-pin",
                    "pm/lock.json",
                    "Unsupported tool archive in pm/lock.json. Check the removed dependencies list.",
                )
            )
        if "termux-docker" in packages:
            builder = packages["termux-docker"]
            digest = builder.get("version")
            image = "termux/termux-docker"
            expected = {"linux-arm64-bionic": {"url": f"docker://{image}@{digest}"}}
            if (not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                    or builder.get("artifacts") != expected):
                findings.append(Finding("builder-pin", "pm/lock.json", "Inconsistent Termux base image pin"))
            else:
                for doc in ("NOTICE", "THIRD_PARTY_LICENSES.txt"):
                    path = REPO_ROOT / doc
                    body = path.read_text(encoding="utf-8") if path.is_file() else ""
                    if image not in body or digest not in body:
                        findings.append(Finding("builder-notice", doc, "Missing Termux build image or current digest"))

    allowed_oauth_ids = set(strip_manifest.get("allowedOAuthClientIds", []))
    for rel in tracked_files:
        if rel in {"scripts/audit-privacy.py", "tests/test_privacy_audit.py"}:
            continue
        p = REPO_ROOT / rel
        if p.suffix.lower() not in PROVENANCE_SCAN_EXTS or not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        is_test = is_test_or_fixture_path(rel)
        for label, rx in PROVENANCE_BAN_PATTERNS:
            if label == "internal-slack-archive" and is_test:
                continue
            if rx.search(txt):
                findings.append(Finding(label, rel, f"Disallowed provenance or credential pattern ({label})"))
        if not is_test and rel != "scripts/test-egress.py" and p.suffix.lower() in {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs"}:
            for lineno, line in enumerate(txt.splitlines(), 1):
                stripped = line.lstrip()
                if stripped.startswith(("#", "//")):
                    continue
                for m in OAUTH_GOOGLE_ID_RE.finditer(line):
                    if m.group(0) not in allowed_oauth_ids:
                        findings.append(
                            Finding(
                                "unregistered-oauth-client-id",
                                rel,
                                f"Unregistered Google OAuth client ID literal: {m.group(0)}",
                                lineno,
                            )
                        )
                if OAUTH_GOOGLE_SECRET_RE.search(line):
                    findings.append(
                        Finding(
                            "unregistered-oauth-client-id",
                            rel,
                            "Hardcoded Google OAuth client secret literal detected",
                            lineno,
                        )
                    )
                for assign_rx in (OAUTH_DIRECT_ASSIGN_RE, OAUTH_ENV_DEFAULT_RE, OAUTH_JS_DIRECT_ASSIGN_RE):
                    am = assign_rx.match(line)
                    if am:
                        val = am.group(1).strip()
                        if val and val.lower() not in OAUTH_PLACEHOLDER_VALUES and val not in allowed_oauth_ids:
                            findings.append(
                                Finding(
                                    "unregistered-oauth-client-id",
                                    rel,
                                    f"Unregistered OAuth client ID literal not in strip-manifest allowedOAuthClientIds: {val}",
                                    lineno,
                                )
                            )

    if not allow_missing_dist:
        for req_notice in strip_manifest.get("requiredDistNotices", []):
            if req_notice.startswith("dist/hgnull.app/") and sys.platform != "darwin" and not (REPO_ROOT / "dist/hgnull.app").exists():
                continue
            np = REPO_ROOT / req_notice
            if not np.is_file() or np.stat().st_size == 0:
                findings.append(Finding("missing-dist-notice", req_notice, f"Required distribution notice missing: {req_notice}"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="hgnull static privacy and zero-egress audit.")
    parser.add_argument(
        "--allow-missing-dist",
        action="store_true",
        help="Do not fail if compiled frontend dist bundles are absent (source-only audit).",
    )
    args = parser.parse_args(argv)

    subprocess.run(["node", str(REPO_ROOT / "scripts/audit-repository.mjs")], cwd=REPO_ROOT, check=True)
    strip_manifest, stubs_manifest = load_manifests()
    banned_domain_specs = [compile_banned_domain(d) for d in strip_manifest["bannedDomains"]]
    findings: list[Finding] = []

    audit_gnull_contract(findings)
    audit_monochrome_surfaces(findings)
    audit_manifests(strip_manifest, stubs_manifest, findings)
    audit_license_and_provenance(strip_manifest, args.allow_missing_dist, findings)
    audit_python_deps(strip_manifest, findings)
    audit_js_deps(strip_manifest, findings)
    scanned_sources = audit_source_files(strip_manifest["bannedDomains"], banned_domain_specs, findings)
    scanned_dist = audit_compiled_dist(
        strip_manifest["bannedDomains"], banned_domain_specs, args.allow_missing_dist, findings
    )

    if findings:
        sys.stderr.write(f"\n[audit:privacy] FAILED with {len(findings)} violation(s):\n\n")
        for f in findings[:80]:
            loc = f"{f.file}:{f.line}" if f.line is not None else f.file
            sys.stderr.write(f"  - [{f.rule}] {loc} — {f.detail}\n")
        if len(findings) > 80:
            sys.stderr.write(f"  ... and {len(findings) - 80} more.\n")
        return 1

    py_dep_count = len(strip_manifest["bannedDependencies"]["python"])
    js_dep_count = len((strip_manifest["bannedDependencies"].get("js") or strip_manifest["bannedDependencies"].get("javascript") or []))
    coverage = "source-only" if args.allow_missing_dist else "source and build"
    print(
        f"[audit:privacy] PASS ({coverage}) — {py_dep_count} banned py deps, {js_dep_count} banned js deps, "
        f"{len(banned_domain_specs)} banned domains, {scanned_sources} source files, "
        f"{scanned_dist} dist files, manifest/stub, Trojan-Source Unicode & personal-leak checks clean."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"[audit:privacy] Cannot complete static checks: {error}")
