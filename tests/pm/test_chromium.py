"""One browser payload serves both headed and headless callers."""
from pathlib import Path

import pytest

import pm
from pm.defaults import default_packages
from pm.lock import Facts, Lockfile
from pm.packages import Chromium
from pm.paths import lockfile_path
from pm.registry import all_packages, walk


@pytest.mark.parametrize("target", sorted(Chromium._CFT))
def test_browser_default_ships_full_chromium_never_the_headless_shell(target):
    names = Lockfile(lockfile_path()).names()
    defaults = default_packages(names, target=target, declined_names=frozenset())
    assert "chromium" in defaults
    closure = {package.name for package in walk(defaults)}
    assert "chromium-headless-shell" not in closure | set(names) | set(all_packages())


@pytest.mark.parametrize(("target", "relative"), [
    ("linux-x64", "chrome-linux64/chrome"),
    ("linux-arm64", "chrome-linux-arm64/chrome"),
    ("darwin-arm64", "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"),
    ("win32-x64", "chrome-win64/chrome.exe"),
    ("win32-arm64", "chrome-win64/chrome.exe"),
])
def test_chromium_binary_and_env_survive_store_relocation(tmp_path, target, relative):
    package = Chromium()
    store = tmp_path / "store"
    entry = store / package.store_entry("1234+145.0.0.0", target)
    executable = entry / relative
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"browser-fixture")
    executable.chmod(0o755)
    assert package.binary(entry, target) == executable
    facts = Facts(store / "facts.json")
    facts.record("chromium", "1234+145.0.0.0", entry.name, package.env(entry, target), store)
    moved = tmp_path / "relocated"
    store.rename(moved)
    env = Facts(moved / "facts.json").env_for("chromium", moved)
    assert package.binary(moved / entry.name, target) == moved / entry.name / relative
    assert env == {"PLAYWRIGHT_BROWSERS_PATH": str(moved)}


def test_locked_chromium_is_patched_chrome_for_testing():
    """The downloader and the lock agree, every target uses the
    Chrome-for-Testing build (linux-arm64 included), the revision and
    store dir meet the Playwright 1.65.0 floor (>= 1254), and the Chrome
    build is at least 159.0.8154.59."""
    package = Chromium()
    lock = Lockfile(lockfile_path())
    version = lock.version(package.name)
    assert version is not None
    revision_str, _, chrome_str = version.partition("+")
    revision = int(revision_str)
    chrome = tuple(int(part) for part in chrome_str.split("."))
    assert revision >= 1254
    assert chrome >= (159, 0, 8154, 59)
    for target in ("linux-x64", "linux-arm64", "darwin-x64", "darwin-arm64", "win32-x64", "win32-arm64"):
        assert package.store_entry(version, target) == f"chromium-{revision}"
        url = lock.artifacts(package.name, target)[0]["url"]
        assert url == package.fetch_url(version, target)
        assert "/builds/cft/" in url


def test_chromium_cache_requires_the_locked_build_and_digest(isolated_store):
    """A Chrome update can reuse the same Playwright directory."""
    package = Chromium()
    target = pm.current_target()
    if package.missing_reason(target):
        pytest.skip(package.missing_reason(target))
    lock = Lockfile(lockfile_path())
    version = lock.version(package.name)
    digest = lock.artifacts(package.name, target)[0]["sha256"]
    entry = isolated_store / package.store_entry(version, target)
    entry.mkdir(parents=True)
    binary = entry / ("chrome.exe" if target.startswith("win32") else "chrome")
    binary.write_bytes(b"browser-fixture")
    binary.chmod(0o755)
    facts = Facts(isolated_store / "facts.json")

    def record(build, sha):
        facts.record(package.name, build, entry.name, package.env(entry, target),
                     isolated_store, target=target, artifacts=[sha])

    record("1254+158.0.8127.88", digest)
    assert pm.installed_package(package.name) is None
    record(version, "0" * 64)
    assert pm.installed_package(package.name) is None
    record(version, digest)
    assert pm.installed_package(package.name).binary == binary
