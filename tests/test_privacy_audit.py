"""Regression tests for the static audit, using isolated source and build trees."""

if __package__:
    from .fixture_security import mentions_host
else:
    from fixture_security import mentions_host

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "metrics.example.invalid"


def load_audit():
    spec = importlib.util.spec_from_file_location(
        "privacy_audit", ROOT / "scripts/audit-privacy.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {spec.name: module}):
        spec.loader.exec_module(module)
    return module


audit = load_audit()


class PrivacyAuditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(audit, "REPO_ROOT", self.root))
        self.enterContext(
            patch.object(audit, "_list_repo_files", side_effect=self.files)
        )

    def files(self):
        return [
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_file()
        ]

    def put(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def put_js_workspace(self, dependency=None):
        projects = (".", "apps/shared", "ui-tui", "ui-tui/packages/hgnull-ink", "web")
        for project in projects:
            self.put(f"{project}/package.json", "{}")
        if dependency:
            importers = "".join(f"  {project}: {{}}\n" for project in projects)
            entry = f"  '{dependency}@1.2.3': {{}}\n"
            self.put(
                "pnpm-lock.yaml",
                f"lockfileVersion: '9.0'\nimporters:\n{importers}"
                f"packages:\n{entry}snapshots:\n{entry}",
            )

    def check_js(self):
        findings = []
        audit.audit_js_deps({"bannedDependencies": {"js": ["@example/tracker"]}}, findings)
        return {(f.rule, f.file) for f in findings}

    def test_requires_pnpm_lock(self):
        self.put_js_workspace()
        self.assertIn(("missing-file", "pnpm-lock.yaml"), self.check_js())

    def test_rejects_scoped_dependency_in_lock(self):
        self.put_js_workspace("@example/tracker-utils")
        self.assertFalse(self.check_js())
        self.put_js_workspace("@example/tracker")
        self.assertIn(("banned-js-dep-in-lock", "pnpm-lock.yaml"), self.check_js())

    def test_scans_nested_package_manifests(self):
        self.put_js_workspace("@example/editor")
        package = "packages/components/nested/package.json"
        for deps in (
            {"@example/tracker": "1.0.0"},
            {"alias": "npm:@example/tracker@1.0.0"},
        ):
            with self.subTest(deps=deps):
                self.put(package, json.dumps({"dependencies": deps}))
                self.assertIn(("banned-js-dep", package), self.check_js())

    def test_requires_all_locked_importers(self):
        self.put_js_workspace("@example/editor")
        lock = self.root / "pnpm-lock.yaml"
        content = lock.read_text(encoding="utf-8").replace("  web: {}\n", "")
        self.put("pnpm-lock.yaml", content)
        self.assertIn(("invalid-lock", "pnpm-lock.yaml"), self.check_js())

    def check_python(self):
        findings = []
        audit.audit_python_deps({"bannedDependencies": {"python": ["tracker-sdk"]}}, findings)
        return {(f.rule, f.file) for f in findings}

    def test_requires_both_python_locks_and_checks_normalized_names(self):
        self.put("pyproject.toml", '[project]\nname = "sample"\n')
        self.put("pm/pyproject.toml", '[project]\nname = "pm"\n')
        self.assertEqual(
            self.check_python(),
            {("missing-file", "uv.lock"), ("missing-file", "pm/uv.lock")},
        )
        self.put("uv.lock", '[[package]]\nname = "sample"\n')
        self.put("pm/uv.lock", '[[package]]\nname = "pm"\n')
        self.assertFalse(self.check_python())
        self.put("pm/uv.lock", '[[package]]\nname = "Tracker_SDK"\n')
        self.assertIn(("banned-python-dep-in-lock", "pm/uv.lock"), self.check_python())

    def put_web(self, root):
        self.put(
            f"{root}/index.html",
            '<link rel="stylesheet" href="/assets/main.css">'
            '<script type="module" src="/assets/main.js"></script>',
        )
        self.put(f"{root}/assets/main.js", "export const message = 'Hello';")
        self.put(f"{root}/assets/main.css", "body { color: #fff }")

    def check_dist(self, platform="linux"):
        findings = []
        with patch.object(sys, "platform", platform):
            audit.audit_compiled_dist(
                [DOMAIN], [audit.compile_banned_domain(DOMAIN)], False, findings
            )
        return {(f.rule, f.file) for f in findings}

    def test_extra_web_build_cannot_replace_the_dashboard(self):
        self.put_web("web/dist")
        self.put("ui-tui/dist/entry.js", "export {};")
        self.assertIn(
            ("missing-compiled-dist", "hermes_cli/web_dist/index.html"), self.check_dist()
        )

    def test_native_app_is_required_on_macos(self):
        self.put_web("hermes_cli/web_dist")
        self.put("ui-tui/dist/entry.js", "export {};")
        executable = "dist/hgnull.app/Contents/MacOS/hgnull-app"
        self.assertIn(("missing-compiled-dist", executable), self.check_dist("darwin"))

    def test_tui_requires_an_entry_even_with_other_chunks(self):
        self.put_web("hermes_cli/web_dist")
        self.put("ui-tui/dist/chunk.js", "export {};")
        self.assertIn(("missing-compiled-dist", "ui-tui/dist/entry.js"), self.check_dist())

    def test_build_outputs_cannot_be_empty(self):
        for path in (
            "hermes_cli/web_dist/index.html",
            "hermes_cli/web_dist/assets/main.js",
            "hermes_cli/web_dist/assets/main.css",
            "ui-tui/dist/entry.js",
        ):
            with self.subTest(path=path):
                self.put_web("hermes_cli/web_dist")
                self.put("ui-tui/dist/entry.js", "export {};")
                self.put(path, "")
                self.assertIn("missing-compiled-dist", {rule for rule, _ in self.check_dist()})

    def test_checks_domains_in_secondary_compiled_assets(self):
        self.put_web("hermes_cli/web_dist")
        self.put("ui-tui/dist/entry.js", "export {};")
        self.assertFalse(self.check_dist())
        path = "hermes_cli/web_dist/assets/extra.js"
        self.put(path, f'const url = "https://{DOMAIN}/stats";')
        self.assertIn(("banned-domain-in-dist", path), self.check_dist())

    def test_native_source_cli_help_and_fixture_text(self):
        repo = json.loads((ROOT / "gnull-contract.json").read_text(encoding="utf-8"))
        product = repo["upstreamRepo"].split("/")[-1].replace("-", " ").title()
        self.put("macos/main.m", f'NSString *url = @"https://{DOMAIN}/";')
        self.put("hermes_cli/main.py", f'parser.add_argument("--info", help="{product}")')
        self.put("tests/test_sample.py", 'message = "Example\u202e"')
        findings = []
        audit.audit_source_files([DOMAIN], [audit.compile_banned_domain(DOMAIN)], findings)
        detected = {(f.rule, f.file) for f in findings}
        for rule, path in (
            ("banned-domain", "macos/main.m"),
            ("upstream-brand-leak", "hermes_cli/main.py"),
            ("trojan-source-unicode", "tests/test_sample.py"),
        ):
            with self.subTest(path=path):
                self.assertIn((rule, path), detected)

    def test_issue_numbers_in_docs_do_not_hide_live_color_or_help_text(self):
        rel = "hermes_cli/example.py"
        product = audit.PRODUCT_NAME.pattern.removeprefix(r"\b").removesuffix(r"\b")
        code = (
            f'"""Internal issue #123456 about {product}."""\n'
            'button = "#123456"\n'
            f'help = "{product}"\n'
        )
        self.assertEqual(
            [n for n, line in audit._strip_comments_for_monochrome(rel, code) if "#123456" in line],
            [2],
        )
        findings = []
        audit._audit_branding(rel, code, findings, frontend=False)
        self.assertEqual([(item.rule, item.line) for item in findings], [("upstream-brand-leak", 3)])

    def test_full_heif_encoder_package_cannot_reenter_lock(self):
        manifest = json.loads((ROOT / "strip-manifest.json").read_text(encoding="utf-8"))
        self.put("pyproject.toml", '[project]\ndependencies = ["pi-heif"]\n')
        self.put("uv.lock", '[[package]]\nname = "pillow_heif"\nversion = "1.8.1"\n')
        findings = []
        audit.audit_python_project(self.root / "pyproject.toml", manifest, findings)
        self.assertIn("banned-python-dep-in-lock", {f.rule for f in findings})

    def test_selection_control_requires_non_default_theme(self):
        self.put("web/src/App.tsx", "export const app = true;")
        path = "web/src/themes/context.tsx"
        for condition, expected in (("!isMonochromeTheme(theme.name) && ", False), ("", True)):
            with self.subTest(condition=condition):
                self.put(path, condition + "<SelectionSwitcher />")
                findings = []
                with patch.object(audit, "MONOCHROME_AUDIT_FILES", (path,)):
                    audit.audit_monochrome_surfaces(findings)
                self.assertEqual(any(f.rule == "monochrome-hue-leak" for f in findings), expected)

    def test_color_checks_apply_to_default_palette_only(self):
        path = "web/src/themes/presets.ts"
        for color, chromatic in (
            ("#fff", False),
            ("rgb(24, 24, 24)", False),
            ("oklch(0.5 0 90)", False),
            ("#f00", True),
            ("rgb(255, 0, 0)", True),
            ("oklch(0.5 0.1 90)", True),
        ):
            with self.subTest(color=color):
                self.put(
                    path,
                    f'const PURE_DARK_OVERRIDES = {{ card: "{color}" }};\n'
                    'export const midnightTheme = { card: "#123456" };\n',
                )
                findings = []
                with patch.object(audit, "MONOCHROME_AUDIT_FILES", (path,)):
                    audit.audit_monochrome_surfaces(findings)
                lines = [f.line for f in findings if f.rule == "monochrome-hue-leak"]
                self.assertEqual(lines, [1] if chromatic else [])

    def test_license_and_provenance_audit_blocks_drift_and_banned_pins(self):
        self.put("LICENSE", "MIT License\n\nCopyright (c) 2026 hgnull contributors\n\nCustom extra clause\n")
        self.put("web/src/index.css", "/* JetBrains Mono — Apache-2.0. */\n")
        self.put("pm/lock.json", '{"packages":{"git":{"artifacts":{"win32-x64":{"url":"https://example.invalid/PortableGit.7z.exe"}}}}}');
        findings = []
        audit.audit_license_and_provenance(
            {"allowedVendorDirs": [], "requiredDistNotices": []},
            True,
            findings,
        )
        rules = {f.rule for f in findings}
        self.assertIn("license-hygiene", rules)
        self.assertIn("missing-font-license", rules)
        self.assertIn("font-license-mismatch", rules)
        self.assertIn("banned-tool-pin", rules)

    def test_tool_pins_and_builder_notices(self):
        digest = "sha256:" + "a" * 64
        url = "docker://termux/termux-docker@" + digest
        def check(value):
            self.put("pm/lock.json", json.dumps({"packages": {"termux-docker": {
                "version": digest, "artifacts": {"linux-arm64-bionic": {"url": value}},
            }}}))
            findings = []
            audit.audit_license_and_provenance({}, True, findings)
            return {f.rule for f in findings}

        for value in ("Microsoft.VC.14.51.CRT.Redist.x64.base.vsix", "libgomp1_14.deb",
                      "another.DEB?example", "another.rpm", "another.VSIX"):
            with self.subTest(value=value):
                self.assertIn("banned-tool-pin", check("https://example.invalid/" + value))
        self.assertIn("builder-notice", check(url))
        for name in ("NOTICE", "THIRD_PARTY_LICENSES.txt"):
            self.put(name, "termux/termux-docker\n" + digest + "\n" + "build environment " * 3)
        self.assertNotIn("builder-notice", check(url))
        self.assertNotIn("builder-pin", check(url))
        for value in (url[:-1] + "b", url.replace("termux/", "another/"), url + ":latest"):
            self.assertIn("builder-pin", check(value))
        self.put("pm/termux_runtime_libs.json", '{"libs":{"sample":{"url":"https://example.invalid/a.deb"}}}')
        self.assertIn("banned-tool-pin", check(url))
        self.put("pm/termux_runtime_libs.json", '{"libs":{},"licenses":null}')
        self.assertNotIn("banned-tool-pin", check(url))

    def test_unscoped_workspaces_must_be_private(self):
        for private in (False, "true", True):
            with self.subTest(private=private):
                self.put("web/package.json", json.dumps({"name": "web", "private": private}))
                findings = []
                audit.audit_license_and_provenance({}, True, findings)
                self.assertEqual(
                    any(f.rule == "non-private-upstream-package" and f.file == "web/package.json"
                        for f in findings), private is not True,
                )

    def test_root_license_rejects_prepended_and_appended_restrictions(self):
        canonical = (
            "MIT License\n\n"
            "Copyright (c) 2026 hgnull contributors\n\n"
            f"{audit.SPDX_MIT_BODY}\n"
        )
        self.put("NOTICE", "N" * 120)
        self.put("THIRD_PARTY_LICENSES.txt", "T" * 120)
        self.put("web/public/fonts-terminal/JetBrainsMono-OFL.txt", "SIL OFL 1.1\n")

        self.put("LICENSE", canonical)
        clean_findings = []
        audit.audit_license_and_provenance({"allowedVendorDirs": [], "requiredDistNotices": []}, True, clean_findings)
        self.assertEqual([f for f in clean_findings if f.rule == "license-hygiene"], [])

        prepended = (
            "MIT License\n\n"
            "Copyright (c) 2026 hgnull contributors\n"
            "No commercial use permitted without written authorization.\n\n"
            f"{audit.SPDX_MIT_BODY}\n"
        )
        self.put("LICENSE", prepended)
        prepended_findings = []
        audit.audit_license_and_provenance({"allowedVendorDirs": [], "requiredDistNotices": []}, True, prepended_findings)
        self.assertTrue(any(f.rule == "license-hygiene" and "preamble" in f.detail for f in prepended_findings))

        appended = f"{canonical}\nAdditional proprietary restriction.\n"
        self.put("LICENSE", appended)
        appended_findings = []
        audit.audit_license_and_provenance({"allowedVendorDirs": [], "requiredDistNotices": []}, True, appended_findings)
        self.assertTrue(any(f.rule == "license-hygiene" for f in appended_findings))

    def test_oauth_client_id_allowlist_enforced(self):
        canonical = (
            "MIT License\n\n"
            "Copyright (c) 2026 hgnull contributors\n\n"
            f"{audit.SPDX_MIT_BODY}\n"
        )
        self.put("LICENSE", canonical)
        self.put("NOTICE", "N" * 120)
        self.put("THIRD_PARTY_LICENSES.txt", "T" * 120)
        self.put("web/public/fonts-terminal/JetBrainsMono-OFL.txt", "SIL OFL 1.1\n")

        manifest = {
            "allowedVendorDirs": [],
            "requiredDistNotices": [],
            "allowedOAuthClientIds": ["app_REGISTERED_ID"],
        }
        self.put(
            "hermes_cli/auth_constants.py",
            'CODEX_OAUTH_CLIENT_ID = os.environ.get("HGNULL_CODEX_OAUTH_CLIENT_ID", "app_REGISTERED_ID")\n',
        )
        ok_findings = []
        audit.audit_license_and_provenance(manifest, True, ok_findings)
        self.assertEqual([f for f in ok_findings if f.rule == "unregistered-oauth-client-id"], [])

        self.put(
            "hermes_cli/auth_constants.py",
            'GOOGLE_OAUTH_CLIENT_ID = "1234567890-abcdef123456.apps.googleusercontent.com"\n'
            'EXTRA_OAUTH_CLIENT_ID = os.environ.get("HGNULL_EXTRA_OAUTH_CLIENT_ID", "unregistered-id-999")\n',
        )
        bad_findings = []
        audit.audit_license_and_provenance(manifest, True, bad_findings)
        oauth_findings = [f for f in bad_findings if f.rule == "unregistered-oauth-client-id"]
        self.assertGreaterEqual(len(oauth_findings), 2)
        self.assertTrue(any(mentions_host(f.detail, "1234567890-abcdef123456.apps.googleusercontent.com") for f in oauth_findings))
        self.assertTrue(any("unregistered-id-999" in f.detail for f in oauth_findings))

    def test_branding_audit_flags_nous_cli_locale_and_skill_leaks(self):
        cases = (
            ("hermes_cli/subcommands/auth.py", 'help="Sign in with a Nous account"\n'),
            ("hermes_cli/subcommands/cloud.py", 'description="Uses Nous sign-in"\n'),
            ("hermes_cli/web_server.py", 'hint = "run `hermes webapp register`"\n'),
            ("locales/en.yaml", 'header: "Nous balance"\n'),
            ("locales/en.yaml", 'hint: "run `hgnull debug share --nous`"\n'),
            ("skills/productivity/pdf/SKILL.md", "if command -v hermes >/dev/null; then\n"),
            ("skills/productivity/pdf/SKILL.md", 'PY="$HOME/.cache/hermes-docs-venv/bin/python"\n'),
            ("skills/creative/humanizer/SKILL.md", "## How to use it in Hermes\n"),
        )
        for rel, content in cases:
            with self.subTest(rel=rel, content=content.strip()):
                findings = []
                audit._audit_branding(rel, content, findings, frontend=False)
                self.assertTrue(
                    any(f.rule == "upstream-brand-leak" for f in findings),
                    f"Expected upstream-brand-leak for {rel}: {content!r}",
                )

    def test_release_bundle_scripts_and_legacy_skill_dir_in_delete_paths(self):
        manifest = json.loads((ROOT / "strip-manifest.json").read_text(encoding="utf-8"))
        delete_paths = set(manifest.get("deletePaths", []))
        for required in (
            "scripts/release.py",
            "scripts/releases",
            "scripts/bundles",
            "skills/autonomous-ai-agents/hermes-agent",
        ):
            self.assertIn(required, delete_paths)
            self.assertFalse((ROOT / required).exists(), f"Expected deleted path to be absent: {required}")


class HardeningEnvSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import hgnull_hardening

        cls.hardening = hgnull_hardening

    def test_env_split_normalizes_bsd_word_separators_and_escapes(self):
        cases = (
            (r"sudo\_id", ["sudo", "id"]),
            (r"FOO=1\_sudo\_\_-n\_id", ["sudo", "-n", "id"]),
            (r'"sudo"\_id', ["sudo", "id"]),
            (r"sudo\tid", ["sudo", "id"]),
            (r"sudo\nid", ["sudo", "id"]),
            (r"sudo\fid", ["sudo", "id"]),
            (r"sudo\vid", ["sudo", "id"]),
            (r"sudo\rid", ["sudo", "id"]),
            (r"sudo\_id\c ignored", ["sudo", "id"]),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.hardening._unwrap_command_tokens(["/usr/bin/env", "-S", payload]),
                    expected,
                )
                with self.assertRaises(PermissionError):
                    self.hardening._check_command_tokens(["/usr/bin/env", "-S", payload])

        # Shell command string containing env -S 'sudo\_id' must also be blocked.
        with self.assertRaises(PermissionError):
            self.hardening._check_shell_command_string(r"env -S 'sudo\_id'")
        with self.assertRaises(PermissionError):
            self.hardening._check_command_tokens(["/usr/bin/env", "-S", r'sh\_-c\_"sudo\_id"'])

        # Literal escaped backslash before underscore is not a separator, and benign commands pass.
        self.assertEqual(
            self.hardening._unwrap_command_tokens(["/usr/bin/env", "-S", r"echo\\_ok"]),
            [r"echo\_ok"],
        )
        self.assertEqual(
            self.hardening._unwrap_command_tokens(["/usr/bin/env", "-S", r"echo\_ok"]),
            ["echo", "ok"],
        )
        self.hardening._check_command_tokens(["/usr/bin/env", "-S", r"echo\_ok"])

    def test_env_split_depth_cap_fails_closed(self):
        import shlex

        # Exactly 8 total expansions unwrap normally.
        nested_ok = "echo ok"
        for _ in range(7):
            nested_ok = f"-S {shlex.quote(nested_ok)}"
        self.assertEqual(
            self.hardening._unwrap_command_tokens(["/usr/bin/env", "-S", nested_ok]),
            ["echo", "ok"],
        )

        # >8 nested -S flags inside a single env fail closed even for a benign inner command.
        nested_too_deep = "echo ok"
        for _ in range(8):
            nested_too_deep = f"-S {shlex.quote(nested_too_deep)}"
        with self.assertRaises(PermissionError):
            self.hardening._unwrap_command_tokens(["/usr/bin/env", "-S", nested_too_deep])
        with self.assertRaises(PermissionError):
            self.hardening._check_command_tokens(["/usr/bin/env", "-S", nested_too_deep])

        # >8 chained `env -S` invocations also fail closed.
        chained_too_deep = "sudo id"
        for _ in range(8):
            chained_too_deep = f"env -S {shlex.quote(chained_too_deep)}"
        with self.assertRaises(PermissionError):
            self.hardening._unwrap_command_tokens(["/usr/bin/env", "-S", chained_too_deep])
        with self.assertRaises(PermissionError):
            self.hardening._check_command_tokens(["/usr/bin/env", "-S", chained_too_deep])


if __name__ == "__main__":
    unittest.main()
