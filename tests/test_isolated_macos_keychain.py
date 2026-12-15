"""Tests for hardened isolated macOS file keychain provisioning and safety rails."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

try:
    import pwd
except ImportError:  # pragma: no cover
    pwd = None  # type: ignore[assignment]

from agent.isolated_macos_keychain import (
    ISOLATED_MACOS_KEYCHAIN_FILENAME,
    ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME,
    ensure_isolated_macos_keychain,
    invalidate_isolated_macos_keychain_cache,
    reset_isolated_macos_keychain_cache,
    resolve_isolated_macos_keychain_paths,
)
from agent import isolation as agent_isolation


def _run_external_security(
    args: list[str],
    env: dict[str, str],
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `/usr/bin/security` from an isolated child Python process (as external CLIs do)."""
    script = (
        "import json, subprocess, sys\n"
        "payload = json.loads(sys.argv[1])\n"
        "kwargs = {'text': True, 'capture_output': True, 'check': False}\n"
        "if payload['stdin'] is not None:\n"
        "    kwargs['input'] = payload['stdin']\n"
        "res = subprocess.run(['/usr/bin/security', *payload['args']], **kwargs)\n"
        "sys.stdout.write(res.stdout)\n"
        "sys.stderr.write(res.stderr)\n"
        "raise SystemExit(res.returncode)\n"
    )
    return subprocess.run(
        [sys.executable, "-I", "-c", script, json.dumps({"args": args, "stdin": stdin_text})],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


class IsolatedMacOsKeychainTests(unittest.TestCase):
    def test_reexports_from_agent_isolation(self):
        self.assertIs(agent_isolation.ensure_isolated_macos_keychain, ensure_isolated_macos_keychain)
        self.assertIs(
            agent_isolation.resolve_isolated_macos_keychain_paths,
            resolve_isolated_macos_keychain_paths,
        )
        self.assertIs(
            agent_isolation.invalidate_isolated_macos_keychain_cache,
            invalidate_isolated_macos_keychain_cache,
        )
        self.assertIs(
            agent_isolation.reset_isolated_macos_keychain_cache,
            reset_isolated_macos_keychain_cache,
        )
        self.assertEqual(ISOLATED_MACOS_KEYCHAIN_FILENAME, "isolated.keychain-db")
        self.assertEqual(ISOLATED_MACOS_KEYCHAIN_PASS_FILENAME, ".keychain-pass")

    def test_guards_reject_non_darwin_missing_dirs_control_chars_roots_and_host_home(self):
        with tempfile.TemporaryDirectory(prefix="isolated-kc-guards-") as tmp:
            self.assertFalse(ensure_isolated_macos_keychain(tmp, platform="linux"))
            self.assertFalse(ensure_isolated_macos_keychain(tmp, platform="win32"))
            self.assertFalse(ensure_isolated_macos_keychain(None, platform="darwin"))
            self.assertFalse(ensure_isolated_macos_keychain("", platform="darwin"))
            self.assertFalse(ensure_isolated_macos_keychain("   ", platform="darwin"))
            self.assertFalse(
                ensure_isolated_macos_keychain(os.path.join(tmp, "does-not-exist"), platform="darwin")
            )
            self.assertFalse(ensure_isolated_macos_keychain(f"{tmp}\nnewline", platform="darwin"))
            self.assertFalse(ensure_isolated_macos_keychain(f"{tmp}\rcarriage", platform="darwin"))
            self.assertFalse(ensure_isolated_macos_keychain(f"{tmp}\0null", platform="darwin"))
            for root in (
                "/",
                "/System",
                "/SYSTEM",
                "/System/Library",
                "/Library",
                "/LIBRARY",
                "/Users",
                "/USERS",
                "/private",
                "/PRIVATE",
                "/var",
                "/VAR",
                "/tmp",
                "/TMP",
                "/etc",
                "/ETC",
                "/opt",
                "/OPT",
                "/usr",
                "/USR",
            ):
                self.assertFalse(ensure_isolated_macos_keychain(root, platform="darwin"))
            host_home = os.path.expanduser("~")
            self.assertFalse(ensure_isolated_macos_keychain(host_home, platform="darwin"))
            self.assertFalse(ensure_isolated_macos_keychain(host_home.upper(), platform="darwin"))
            self.assertFalse(ensure_isolated_macos_keychain(Path.home(), platform="darwin"))
            if pwd is not None and hasattr(os, "getuid"):
                pw_home = pwd.getpwuid(os.getuid()).pw_dir
                self.assertFalse(ensure_isolated_macos_keychain(pw_home, platform="darwin"))
                self.assertFalse(ensure_isolated_macos_keychain(pw_home.upper(), platform="darwin"))
            env_home = os.environ.get("HOME")
            if env_home:
                self.assertFalse(ensure_isolated_macos_keychain(env_home, platform="darwin"))
                self.assertFalse(ensure_isolated_macos_keychain(env_home.upper(), platform="darwin"))
            self.assertFalse(os.path.exists(os.path.join(tmp, "Library")))

    @unittest.skipUnless(sys.platform == "darwin", "macOS-only keychain symlink traversal checks")
    def test_rejects_symlink_traversal_without_mutating_targets(self):
        reset_isolated_macos_keychain_cache()
        with (
            tempfile.TemporaryDirectory(prefix="isolated-kc-sym-") as tmp,
            tempfile.TemporaryDirectory(prefix="isolated-kc-outside-") as outside,
        ):
            # Case 1: Library/Preferences is a symlink pointing outside synthetic HOME.
            os.makedirs(os.path.join(tmp, "Library"), mode=0o700, exist_ok=True)
            os.symlink(outside, os.path.join(tmp, "Library", "Preferences"))
            self.assertFalse(ensure_isolated_macos_keychain(tmp, platform="darwin"))
            self.assertEqual(os.listdir(outside), [])

            # Case 2: .keychain-pass is a symlink to an outside sentinel file.
            sentinel = Path(outside) / "sentinel.txt"
            sentinel.write_text("do-not-overwrite", encoding="utf-8")
            with tempfile.TemporaryDirectory(prefix="isolated-kc-sym2-") as tmp2:
                kc_dir = os.path.join(tmp2, "Library", "Keychains")
                os.makedirs(kc_dir, mode=0o700, exist_ok=True)
                os.symlink(str(sentinel), os.path.join(kc_dir, ".keychain-pass"))
                self.assertFalse(ensure_isolated_macos_keychain(tmp2, platform="darwin"))
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "do-not-overwrite")

            # Case 3: isolated.keychain-db is a symlink to an outside sentinel file.
            with tempfile.TemporaryDirectory(prefix="isolated-kc-sym3-") as tmp3:
                kc_dir = os.path.join(tmp3, "Library", "Keychains")
                os.makedirs(kc_dir, mode=0o700, exist_ok=True)
                os.symlink(str(sentinel), os.path.join(kc_dir, "isolated.keychain-db"))
                self.assertFalse(ensure_isolated_macos_keychain(tmp3, platform="darwin"))
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "do-not-overwrite")

            # Case 4: home_dir itself is a symlink to an outside directory.
            with tempfile.TemporaryDirectory(prefix="isolated-kc-sym4-") as tmp4:
                home_link = os.path.join(tmp4, "home-symlink")
                os.symlink(outside, home_link)
                self.assertFalse(
                    ensure_isolated_macos_keychain(home_link, platform="darwin", create_home_dir=True)
                )
                self.assertFalse(os.path.exists(os.path.join(outside, "Library")))

            # Case 5: an ancestor symlink redirects into real host HOME or /System.
            with tempfile.TemporaryDirectory(prefix="isolated-kc-sym5-") as tmp5:
                host_link = os.path.join(tmp5, "host-link")
                os.symlink(os.path.expanduser("~"), host_link)
                self.assertFalse(
                    ensure_isolated_macos_keychain(
                        os.path.join(host_link, ".hgnull-nonexistent-probe"),
                        platform="darwin",
                        create_home_dir=True,
                    )
                )
                sys_link = os.path.join(tmp5, "sys-link")
                os.symlink("/System", sys_link)
                self.assertFalse(
                    ensure_isolated_macos_keychain(
                        os.path.join(sys_link, "sub"),
                        platform="darwin",
                        create_home_dir=True,
                    )
                )

    @unittest.skipUnless(sys.platform == "darwin", "macOS-only live file keychain test")
    def test_provisions_unlocks_recovers_and_leaves_host_keychain_untouched(self):
        reset_isolated_macos_keychain_cache()
        host_default_before = subprocess.run(
            ["/usr/bin/security", "default-keychain"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        host_list_before = subprocess.run(
            ["/usr/bin/security", "list-keychains"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout

        with tempfile.TemporaryDirectory(prefix="isolated kc test-") as parent:
            target_home = os.path.join(parent, "nested-home")
            self.assertTrue(
                ensure_isolated_macos_keychain(target_home, platform="darwin", create_home_dir=True)
            )
            canonical_home = os.path.realpath(target_home)
            paths = resolve_isolated_macos_keychain_paths(canonical_home)

            self.assertTrue(os.path.isfile(paths.keychain_path))
            self.assertTrue(os.path.isfile(paths.pass_file_path))
            self.assertTrue(os.path.isfile(paths.security_plist_path))
            self.assertEqual(stat.S_IMODE(os.stat(paths.library_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(paths.keychains_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(paths.preferences_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(paths.keychain_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(paths.pass_file_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(paths.security_plist_path).st_mode), 0o600)

            isolated_env = {"PATH": "/usr/bin:/bin", "HOME": canonical_home, "USER": "testuser"}
            default_kc = subprocess.run(
                ["/usr/bin/security", "default-keychain"],
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(default_kc.returncode, 0)
            self.assertIn(paths.keychain_path, default_kc.stdout)

            info_kc = subprocess.run(
                ["/usr/bin/security", "show-keychain-info", paths.keychain_path],
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(info_kc.returncode, 0)

            service = "Claude Code-credentials-01234567"
            payload = json.dumps({"claudeAiOauth": {"accessToken": "synthetic-token"}})
            hex_payload = payload.encode("utf-8").hex()

            add_res = subprocess.run(
                ["/usr/bin/security", "-i"],
                input=f'add-generic-password -U -a "testuser" -s "{service}" -X "{hex_payload}"\n',
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(add_res.returncode, 0)

            # Simulate lock, then force_unlock while cache is still fresh.
            lock_res = subprocess.run(
                ["/usr/bin/security", "lock-keychain", paths.keychain_path],
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(lock_res.returncode, 0)

            self.assertTrue(
                ensure_isolated_macos_keychain(target_home, platform="darwin", force_unlock=True)
            )

            find_res = _run_external_security(
                ["find-generic-password", "-a", "testuser", "-s", service, "-w"],
                env=isolated_env,
            )
            self.assertEqual(find_res.returncode, 0, msg=find_res.stderr)
            self.assertEqual(find_res.stdout.strip(), payload)

            # Deleting com.apple.security.plist must self-heal on next call.
            os.unlink(paths.security_plist_path)
            self.assertTrue(ensure_isolated_macos_keychain(target_home, platform="darwin"))
            self.assertTrue(os.path.isfile(paths.security_plist_path))

            del_res = subprocess.run(
                ["/usr/bin/security", "delete-generic-password", "-a", "testuser", "-s", service],
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(del_res.returncode, 0)

            # Missing .keychain-pass while keychain exists must self-heal and recreate.
            os.unlink(paths.pass_file_path)
            invalidate_isolated_macos_keychain_cache(target_home)
            self.assertTrue(
                ensure_isolated_macos_keychain(target_home, platform="darwin", force_unlock=True)
            )
            add_after_missing = subprocess.run(
                ["/usr/bin/security", "-i"],
                input=f'add-generic-password -U -a "testuser" -s "{service}" -X "{hex_payload}"\n',
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(add_after_missing.returncode, 0)

            # Wrong passphrase in .keychain-pass while keychain exists must also self-heal.
            Path(paths.pass_file_path).write_text("0" * 64 + "\n", encoding="utf-8")
            os.chmod(paths.pass_file_path, 0o600)
            invalidate_isolated_macos_keychain_cache(target_home)
            self.assertTrue(
                ensure_isolated_macos_keychain(target_home, platform="darwin", force_unlock=True)
            )
            add_after_wrong_pass = subprocess.run(
                ["/usr/bin/security", "-i"],
                input=f'add-generic-password -U -a "testuser" -s "{service}" -X "{hex_payload}"\n',
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(add_after_wrong_pass.returncode, 0)

            # Verify host user's default keychain and search list were never mutated.
            host_default_after = subprocess.run(
                ["/usr/bin/security", "default-keychain"],
                capture_output=True,
                text=True,
                check=False,
            ).stdout
            host_list_after = subprocess.run(
                ["/usr/bin/security", "list-keychains"],
                capture_output=True,
                text=True,
                check=False,
            ).stdout
            self.assertEqual(host_default_after, host_default_before)
            self.assertEqual(host_list_after, host_list_before)

    @unittest.skipUnless(sys.platform == "darwin", "macOS-only transient error preservation test")
    def test_transient_errors_preserve_existing_valid_keychain(self):
        reset_isolated_macos_keychain_cache()
        with tempfile.TemporaryDirectory(prefix="isolated-kc-transient-") as tmp:
            target_home = os.path.join(tmp, "home")
            self.assertTrue(
                ensure_isolated_macos_keychain(target_home, platform="darwin", create_home_dir=True)
            )
            canonical_home = os.path.realpath(target_home)
            paths = resolve_isolated_macos_keychain_paths(canonical_home)
            isolated_env = {"PATH": "/usr/bin:/bin", "HOME": canonical_home, "USER": "testuser"}

            service = "Claude Code-credentials-transient"
            payload = json.dumps({"claudeAiOauth": {"accessToken": "preserve-me"}})
            hex_payload = payload.encode("utf-8").hex()
            add_res = subprocess.run(
                ["/usr/bin/security", "-i"],
                input=f'add-generic-password -U -a "testuser" -s "{service}" -X "{hex_payload}"\n',
                env=isolated_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(add_res.returncode, 0)

            orig_pass = Path(paths.pass_file_path).read_text(encoding="utf-8")
            orig_kc_inode = os.stat(paths.keychain_path).st_ino

            # 1. Spawn error (missing security binary) must fail closed WITHOUT wiping the keychain.
            invalidate_isolated_macos_keychain_cache(target_home)
            self.assertFalse(
                ensure_isolated_macos_keychain(
                    target_home,
                    platform="darwin",
                    force_unlock=True,
                    security_binary=os.path.join(tmp, "no-such-security"),
                )
            )
            self.assertEqual(Path(paths.pass_file_path).read_text(encoding="utf-8"), orig_pass)
            self.assertEqual(os.stat(paths.keychain_path).st_ino, orig_kc_inode)

            # 2. Config contention (unlock succeeds, set-keychain-settings fails) must NOT wipe the keychain.
            flaky_security = Path(tmp) / "flaky-security"
            flaky_security.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "if len(sys.argv) > 1 and sys.argv[1] == '-i':\n"
                "    sys.exit(0)\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
            flaky_security.chmod(0o700)
            invalidate_isolated_macos_keychain_cache(target_home)
            self.assertFalse(
                ensure_isolated_macos_keychain(
                    target_home,
                    platform="darwin",
                    force_unlock=True,
                    security_binary=str(flaky_security),
                )
            )
            self.assertEqual(Path(paths.pass_file_path).read_text(encoding="utf-8"), orig_pass)
            self.assertEqual(os.stat(paths.keychain_path).st_ino, orig_kc_inode)

            # 3. Non-auth exit 1 on unlock (e.g. sandbox Mach IPC denial) must NOT wipe the keychain.
            transient_unlock_err = Path(tmp) / "transient-unlock-err"
            transient_unlock_err.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "sys.stderr.write('sandbox Mach IPC denied\\n')\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
            transient_unlock_err.chmod(0o700)
            invalidate_isolated_macos_keychain_cache(target_home)
            self.assertFalse(
                ensure_isolated_macos_keychain(
                    target_home,
                    platform="darwin",
                    force_unlock=True,
                    security_binary=str(transient_unlock_err),
                )
            )
            self.assertEqual(Path(paths.pass_file_path).read_text(encoding="utf-8"), orig_pass)
            self.assertEqual(os.stat(paths.keychain_path).st_ino, orig_kc_inode)

            # 4. Trailing-whitespace home dir must provision inside the exact target path, never a sibling.
            trail_home = os.path.join(tmp, "dir_trail ")
            sibling_home = os.path.join(tmp, "dir_trail")
            self.assertTrue(
                ensure_isolated_macos_keychain(trail_home, platform="darwin", create_home_dir=True)
            )
            self.assertTrue(os.path.isdir(trail_home))
            self.assertFalse(os.path.exists(sibling_home))

            # Real /usr/bin/security still unlocks the preserved keychain and reads the original secret.
            self.assertTrue(
                ensure_isolated_macos_keychain(target_home, platform="darwin", force_unlock=True)
            )
            find_res = _run_external_security(
                ["find-generic-password", "-a", "testuser", "-s", service, "-w"],
                env=isolated_env,
            )
            self.assertEqual(find_res.returncode, 0, msg=find_res.stderr)
            self.assertEqual(find_res.stdout.strip(), payload)


if __name__ == "__main__":
    unittest.main()
