"""skills/.hub/lock.json and taps.json survive concurrent writers from different processes.

The desktop/TUI skill install RPC and the CLI ``hermes skills install/uninstall`` rewrite the same
lock.json from different processes. An in-place rewrite left it empty between truncate and write
(a torn read: the next ``record_install`` loaded ``EMPTY``); an unlocked load → mutate → save let
the last writer put back the snapshot it loaded, dropping the provenance of every skill another
process recorded meanwhile.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.file_write_observer import observe_file_writes
from tools.skills_hub import HubLockFile, TapsManager

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WRITES_PER_PROCESS = 150

_WRITER = textwrap.dedent("""
    import sys, time
    from pathlib import Path
    from tools.skills_hub import HubLockFile, TapsManager

    hub, tag, count, go = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
    while not go.exists():
        time.sleep(0.001)
    lock, taps = HubLockFile(hub / "lock.json"), TapsManager(hub / "taps.json")
    for i in range(count):
        name = f"{tag}-{i}"
        lock.record_install(
            name=name, source="github", identifier=f"o/r/{name}", trust_level="community",
            scan_verdict="safe", skill_hash="sha256:0", install_path=name, files=["SKILL.md"],
        )
        taps.add(f"o/{name}")
""")


def _seed(lock: HubLockFile, names: list[str]) -> None:
    lock.save({"version": 1, "installed": {
        name: {"source": "github", "identifier": f"o/r/{name}", "install_path": name, "files": ["SKILL.md"]}
        for name in names
    }})


def test_concurrent_processes_keep_every_install_and_tap(tmp_path):
    hub = tmp_path / "skills" / ".hub"
    hub.mkdir(parents=True)
    go = tmp_path / "go"
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(hub), tag, str(_WRITES_PER_PROCESS), str(go)],
            cwd=_REPO_ROOT, stderr=subprocess.PIPE, text=True,
        )
        for tag in ("cli", "desktop")
    ]
    go.touch()
    for writer in writers:
        _, stderr = writer.communicate(timeout=120)
        assert writer.returncode == 0, stderr

    expected = sorted(f"{tag}-{i}" for tag in ("cli", "desktop") for i in range(_WRITES_PER_PROCESS))
    assert sorted(HubLockFile(hub / "lock.json").load()["installed"]) == expected
    assert sorted(t["repo"] for t in TapsManager(hub / "taps.json").list_taps()) == [f"o/{name}" for name in expected]


def test_reader_mid_save_sees_complete_hub_state(tmp_path):
    lock_path = tmp_path / "lock.json"
    taps_path = tmp_path / "taps.json"
    lock = HubLockFile(lock_path)
    taps = TapsManager(taps_path)
    _seed(lock, ["alpha", "beta"])
    taps.save([{"repo": "o/one", "path": "skills/"}])
    seen = []

    with observe_file_writes(lambda: seen.append((sorted(HubLockFile(lock_path).load()["installed"]),
                                                  [t["repo"] for t in TapsManager(taps_path).list_taps()]))):
        lock.record_uninstall("beta")
        taps.add("o/two")

    assert seen
    assert all(installed and repos for installed, repos in seen), seen
    assert sorted(lock.load()["installed"]) == ["alpha"]
    assert [t["repo"] for t in taps.list_taps()] == ["o/one", "o/two"]


@pytest.mark.require_symlinks
def test_linked_state_never_seeds_or_receives_an_update(tmp_path):
    for name in ("lock.json", "taps.json"):
        target = tmp_path / ("saved-" + name)
        link = tmp_path / name
        target.write_text('{"installed":{"old":{}},"taps":[{"repo":"org/old"}]}')
        before = target.read_bytes()
        link.symlink_to(target)
        with pytest.raises(OSError):
            if name == "lock.json":
                HubLockFile(link).record_install(
                    "new", "github", "org/new", "community", "safe", "fixture", "new", ["SKILL.md"],
                )
            else:
                TapsManager(link).add("org/new")
        assert link.is_symlink() and target.read_bytes() == before


@pytest.mark.require_symlinks
def test_redirected_parent_cannot_create_hub_or_lock_files(tmp_path):
    for component in ("skills", ".hub"):
        home = tmp_path / component / "profile"
        outside = tmp_path / component / "outside"
        outside.mkdir(parents=True)
        hub = home / "skills" / ".hub"
        link = home / "skills" if component == "skills" else hub
        link.parent.mkdir(parents=True)
        link.symlink_to(outside, target_is_directory=True)
        for state in (HubLockFile(hub / "lock.json"), TapsManager(hub / "taps.json")):
            with pytest.raises(OSError):
                state._update(lambda _: True)
            assert not list(outside.iterdir())


@pytest.mark.require_symlinks
def test_lock_and_update_stay_in_validated_hub_after_directory_swap(tmp_path, monkeypatch):
    import inspect
    import os

    if inspect.unwrap(os.open) not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("Descriptor-relative hub operations required")
    hub = tmp_path / "skills" / ".hub"
    hub.mkdir(parents=True)
    original = hub.with_name("original")
    outside = tmp_path / "outside"
    outside.mkdir()
    taps = TapsManager(hub / "taps.json")
    lock = taps._state_lock

    def swap_then_lock(target, directory):
        hub.rename(original)
        hub.symlink_to(outside, target_is_directory=True)
        return lock(target, directory)

    monkeypatch.setattr(taps, "_state_lock", swap_then_lock)
    assert taps.add("org/new")
    assert not list(outside.iterdir())
    assert (original / "taps.json.lock").is_file()
    assert TapsManager(original / "taps.json").list_taps()[0]["repo"] == "org/new"
