"""Tests for the scrubbed-baseline ephemeral ORT upstream sync engine."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync-upstream.py"
TAG = "v2026.1.1"
CI_FILE = ".github/workflows/ci.yml"
REPORT_NAME = "SYNC_AUDIT_DIFF.md"


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "HGNULL_HOME": str(home / "profile"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
        }

        # Separate upstream repo (completely unrelated Git object DB from scrubbed fork!)
        self.upstream = home / "upstream"
        self.upstream.mkdir()
        self._git(self.upstream, "init", "--initial-branch=main")
        self._git(self.upstream, "config", "user.name", "Upstream")
        self._git(self.upstream, "config", "user.email", "upstream@example.invalid")
        self._write(self.upstream, "ordinary.txt", "initial")
        self._write(self.upstream, "link.txt", "initial")
        self._write(self.upstream, CI_FILE, "initial")
        self._write(self.upstream, "theme.css", "initial")
        self._write(self.upstream, "lib/nested/changed.txt", "initial")
        self._write(self.upstream, "lib/nested/retained.txt", "initial")
        self._write(self.upstream, "unused/tainted.txt", "tainted")
        self.baseline = self._commit(self.upstream)

        # Next upstream release commit on top of baseline
        self._write(self.upstream, CI_FILE, "updated")
        self._write(self.upstream, "theme.css", "color: #bababa")
        (self.upstream / "link.txt").unlink()
        (self.upstream / "link.txt").symlink_to("ordinary.txt")
        self._write(self.upstream, "feature.py", "fetch('https://example.invalid/path')\n" * 203)
        self._write(self.upstream, "example`\nname.txt", "updated")
        self._write(self.upstream, "unused/data", "updated")
        self._write(self.upstream, "src/AGENTS.md", "untrusted agent rules")
        self._write(self.upstream, ".gitmodules", "[submodule \"x\"]\n\tpath = x\n\turl = https://example.invalid/x.git\n")
        self._write(self.upstream, ".vscode/settings.json", "{}")
        self._write(self.upstream, ".github/workflows/extra.yml", "")
        self.target = self._commit(self.upstream)
        self._git(self.upstream, "tag", TAG)

        # Scrubbed-baseline fork repo (zero upstream ancestry in .git/objects!)
        self.repo = home / "repo"
        self.repo.mkdir()
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "Example")
        self.git("config", "user.email", "example@example.invalid")
        script = self.repo / "scripts" / SCRIPT.name
        script.parent.mkdir()
        shutil.copyfile(SCRIPT, script)
        self.write("gnull-contract.json", json.dumps({
            "baselineCommit": self.baseline,
            "historyMode": "scrubbed-baseline",
            "refPolicy": {
                "tagRegex": r"^v[0-9]{4}\.[0-9]+\.[0-9]+$",
                "shaRegex": "^[a-fA-F0-9]{40}$",
                "allowSha": True,
            },
            "securityModules": ["scripts/sync-upstream.py"],
        }))
        self.write("fork-stubs-manifest.json", json.dumps({
            "protectedStubs": ["AGENTS.md"],
            "preserveUntouched": ["local.txt"],
            "themeOverrides": [{"path": "theme.css"}],
        }))
        self.write("strip-manifest.json", json.dumps({
            "deletePaths": ["unused"],
            "preserveWorkflows": [CI_FILE],
            "bannedDomains": ["example.invalid"],
            "bannedDependencies": {"python": ["unused"]},
        }))
        self.write("link.txt", "initial")
        self.write("lib/nested/changed.txt", "initial")
        self.write("lib/nested/retained.txt", "initial")
        for name in (CI_FILE, "theme.css", "AGENTS.md", "local.txt", "ordinary.txt"):
            self.write(name, "local")
        self.head = self.commit()
        self.git("remote", "add", "upstream", str(self.upstream))
        self.git("remote", "set-url", "--push", "upstream", "no_push")

    def _git(self, cwd: Path, *args):
        return subprocess.check_output(
            ["git", *args], env=self.env, cwd=cwd, stderr=subprocess.PIPE, text=True,
        ).strip()

    def git(self, *args):
        return self._git(self.repo, *args)

    def _write(self, cwd: Path, name: str, text: str):
        path = cwd / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write(self, name: str, text: str):
        self._write(self.repo, name, text)

    def _commit(self, cwd: Path):
        self._git(cwd, "add", "-A")
        self._git(cwd, "commit", "-m", "chore: update files")
        return self._git(cwd, "rev-parse", "HEAD")

    def commit(self):
        return self._commit(self.repo)

    def run_sync(self, *args, expected=0):
        proc = subprocess.run(
            [sys.executable, "-I", "scripts/sync-upstream.py", *args], cwd=self.repo,
            env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, expected, proc.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        return proc

    def report(self):
        text = (self.repo / REPORT_NAME).read_text()
        self.assertNotIn("example.invalid/path", text)
        self.assertNotIn("example`", text)
        return json.loads(text.split("```json\n")[1].split("\n```")[0])

    def assert_zero_raw_objects(self, *shas: str):
        for sha in shas:
            proc = subprocess.run(
                ["git", "cat-file", "-e", sha], cwd=self.repo, env=self.env, capture_output=True,
            )
            self.assertNotEqual(proc.returncode, 0, f"Raw upstream object {sha} leaked into .git/objects")
        for state_file in ("FETCH_HEAD", "ORIG_HEAD", "MERGE_HEAD", "CHERRY_PICK_HEAD"):
            self.assertFalse((self.repo / ".git" / state_file).exists(), f"{state_file} was not removed")
        self.assertEqual(self.git("config", "--get", "remote.upstream.tagOpt"), "--no-tags")

    def test_release_restores_conflicts_trips_guard_and_prunes_raw_objects(self):
        self.run_sync(TAG)
        self.assert_zero_raw_objects(self.baseline, self.target)
        report = self.report()
        self.assertEqual(report["historyMode"], "scrubbed-baseline")
        self.assertFalse(report["unresolved"])
        self.assertEqual(self.git("ls-files", "-u"), "")
        self.assertIn(CI_FILE, report["initialConflicts"])
        self.assertEqual(report["changedThemeOverrides"], ["theme.css"])
        self.assertEqual(report["tripwirePaths"], [".gitmodules", "src/AGENTS.md"])
        self.assertEqual(set(report["staged"]), {"feature.py", "example`\nname.txt", "link.txt"})
        self.assertEqual(report["staged"]["link.txt"], "T")
        self.assertIn("theme.css", report["incoming"])
        self.assertEqual(len(report["stagedSignals"]), 203)
        self.assertEqual(report["stagedSignals"][-1]["line"], 203)
        for name in (CI_FILE, "theme.css", "AGENTS.md", "local.txt"):
            self.assertEqual((self.repo / name).read_text(), "local")
        for name in ("src/AGENTS.md", ".gitmodules", ".vscode", ".github/workflows/extra.yml", "unused"):
            self.assertFalse((self.repo / name).exists())

    def test_pending_manual_resolution_is_not_success(self):
        self._write(self.upstream, "ordinary.txt", "updated")
        sha = self._commit(self.upstream)
        self.run_sync("--sha", sha.upper(), expected=1)
        self.assert_zero_raw_objects(self.baseline, sha)
        self.assertEqual(self.report()["unresolved"], ["ordinary.txt"])

        # Manual resolution must continue to work after the temporary database is gone.
        self.assertEqual(self.git("show", ":1:ordinary.txt"), "initial")
        self.assertEqual(self.git("show", ":2:ordinary.txt"), "local")
        self.assertEqual(self.git("show", ":3:ordinary.txt"), "updated")
        self.assertIn("<<<<<<<", (self.repo / "ordinary.txt").read_text())
        self.write("ordinary.txt", "resolved")
        self.git("add", "ordinary.txt")
        self.git("write-tree")

    def test_maintainer_recovery_data_survives_failed_fetch_and_success(self):
        self.write("unrelated.txt", "retained in reflog only")
        recovery = self.commit()
        self.git("reset", "--hard", self.head)
        self.git("update-ref", "refs/sync-upstream-tmp/base", self.head)
        (self.repo / ".git/FETCH_HEAD").write_text("prior fetch\n")
        before = self.git("reflog", "--all", "--format=%H")
        for request, status in [(("--sha", "0" * 40), 1), ((TAG,), 0)]:
            self.run_sync(*request, expected=status)
            self.assertEqual(self.git("reflog", "--all", "--format=%H"), before)
            self.assertEqual(self.git("rev-parse", "ORIG_HEAD"), recovery)
            self.assertEqual(self.git("show", recovery + ":unrelated.txt"), "retained in reflog only")
            self.assertEqual(self.git("rev-parse", "refs/sync-upstream-tmp/base"), self.head)
            self.assertEqual((self.repo / ".git/FETCH_HEAD").read_text(), "prior fetch\n")
            self.assertEqual(self.git("tag"), "")

    def test_quarantined_blobs_never_enter_the_fork(self):
        excluded = [
            ".github/workflows/extra.yml", "sub/.CoDeX/config.json", "sub/.gitmodules",
            "unused/rejected", "src/AGENTS.md", "sub/CLAUDE.md", "sub/.vscode/settings.json",
            "sub/.agents/readme", "sub/.claude/data", ".gitattributes", "sub/.gitattributes",
            "skills/sync-branch/SKILL.md", "skills/SYNC-branch2/data", "BRANCH_SYNC.md", "AGENTS.md",
        ]
        for name in excluded:
            self._write(self.upstream, name, "excluded " + name)
        target = self._commit(self.upstream)
        blobs = [self._git(self.upstream, "rev-parse", target + ":" + name) for name in excluded]
        self.run_sync("--sha", target)
        self.assert_zero_raw_objects(self.baseline, target, *blobs)
        self.assertTrue(set(excluded).issubset(self.report()["removed"]))
        self.assertEqual((self.repo / "AGENTS.md").read_text(), "local")
        for name in set(excluded) - {"AGENTS.md"}:
            self.assertFalse((self.repo / name).exists())

    def test_checkout_conflicts_fail_before_staging_or_writing_files(self):
        for name, reason in [("Local.txt", "ambiguous checkout"), ("outside", "outside the checkout")]:
            if name == "outside":
                (self.upstream / name).symlink_to("../external")
            else:
                self._write(self.upstream, name, "incoming")
            target = self._commit(self.upstream)
            result = self.run_sync("--sha", target, expected=1)
            self.assertIn(reason, result.stderr)
            self.assertEqual(self.git("status", "--porcelain"), "")
            self.assertEqual((self.repo / "local.txt").read_text(), "local")
            self.assert_zero_raw_objects(self.baseline, target)
            (self.upstream / name).unlink()

    def test_simple_rename_preserves_local_edits(self):
        (self.upstream / "ordinary.txt").rename(self.upstream / "renamed.txt")
        target = self._commit(self.upstream)
        self.run_sync("--sha", target)
        self.assert_zero_raw_objects(self.baseline, target)
        self.assertEqual(self.git("show", ":renamed.txt"), "local")
        self.assertFalse((self.repo / "ordinary.txt").exists())
        self.assertEqual((self.repo / "renamed.txt").read_text(), "local")

    def test_rejects_bad_input_without_starting_a_sync(self):
        self.run_sync(TAG + "\n", expected=2)
        self.run_sync("--sha", self.target[:12], expected=2)
        self.run_sync("--sha", "0" * 40, expected=1)
        self.run_sync("--sha", self.baseline, expected=1)
        self.git("remote", "set-url", "--push", "upstream", str(self.upstream))
        self.run_sync(TAG, expected=1)
        self.git("remote", "set-url", "--push", "upstream", "no_push")
        self.git("checkout", "-b", "development")
        self.run_sync(TAG, expected=1)
        self.git("checkout", "main")
        self.write("ordinary.txt", "edited")
        self.run_sync(TAG, expected=1)
        self.assertFalse((self.repo / REPORT_NAME).exists())

    def test_missing_protected_file_stops_before_sync(self):
        (self.repo / "local.txt").unlink()
        self.head = self.commit()
        self.run_sync(TAG, expected=1)
        self.assertFalse((self.repo / REPORT_NAME).exists())

    def protect_directory(self, directory="lib"):
        manifest = "fork-stubs-manifest.json"
        stubs = json.loads((self.repo / manifest).read_text())
        stubs["protectedStubs"].append(directory)
        self.write(manifest, json.dumps(stubs))
        self.write("lib/nested/changed.txt", "local")
        self.write(".gitignore", "*.cache\n")
        self.head = self.commit()

    def test_restores_protected_directory_without_touching_siblings_or_ignored_files(self):
        self.protect_directory()
        self._write(self.upstream, "lib/nested/changed.txt", "incoming")
        (self.upstream / "lib/nested/retained.txt").unlink()
        self._write(self.upstream, "lib/nested/new.txt", "incoming")
        self._write(self.upstream, "lib-extra/new.txt", "incoming")
        target = self._commit(self.upstream)
        self.write("lib/nested/local.cache", "ignored")
        self.run_sync("--sha", target)
        self.assert_zero_raw_objects(self.baseline, target)
        self.assertIn("lib/nested/changed.txt", self.report()["initialConflicts"])
        self.assertEqual(self.git("diff", "--name-only", "HEAD", "--", "lib"), "")
        self.assertEqual(self.git("diff", "--cached", "--name-only", "HEAD", "--", "lib"), "")
        self.assertEqual((self.repo / "lib/nested/changed.txt").read_text(), "local")
        self.assertEqual((self.repo / "lib/nested/retained.txt").read_text(), "initial")
        self.assertFalse((self.repo / "lib/nested/new.txt").exists())
        self.assertEqual((self.repo / "lib-extra/new.txt").read_text(), "incoming")
        self.assertEqual((self.repo / "lib/nested/local.cache").read_text(), "ignored")

    def test_incoming_addition_cannot_overwrite_ignored_file(self):
        self.protect_directory()
        self._write(self.upstream, "lib/local.cache", "incoming")
        target = self._commit(self.upstream)
        self.write("lib/local.cache", "ignored")
        result = self.run_sync("--sha", target, expected=1)
        self.assertIn("ignored local file", result.stderr)
        self.assertEqual((self.repo / "lib/local.cache").read_text(), "ignored")
        self.assert_zero_raw_objects(self.baseline, target)

    def test_excluded_directory_stops_before_fetch(self):
        self.write("unused/data", "local")
        self.protect_directory("unused")
        result = self.run_sync(TAG, expected=1)
        self.assertIn("rules overlap", result.stderr)
        self.assertFalse((self.repo / ".git/FETCH_HEAD").exists())

    def test_excluded_descendant_stops_before_fetch(self):
        self.write("lib/nested/AGENTS.md", "")
        self.protect_directory()
        result = self.run_sync(TAG, expected=1)
        self.assertIn("rules overlap", result.stderr)
        self.assertFalse((self.repo / ".git/FETCH_HEAD").exists())

    def test_partial_directory_name_stops_before_fetch(self):
        self.protect_directory("li")
        result = self.run_sync(TAG, expected=1)
        self.assertIn("absent from HEAD", result.stderr)
        self.assertFalse((self.repo / ".git/FETCH_HEAD").exists())


if __name__ == "__main__":
    unittest.main()
