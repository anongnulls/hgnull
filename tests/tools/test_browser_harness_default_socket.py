"""Each CLI profile must own a usable browser socket, even with a long home path."""
import json
import os
import socket
import stat
from pathlib import Path

import pytest

import tools.browser_use_cli as bu_cli
from tools import browser_harness_dirs as harness_dirs
from browser import session as bs


@pytest.fixture
def harness_env(tmp_path, monkeypatch):
    """A fake harness CLI that echoes the env it was launched with; returns a driver."""
    for key in ("BU_NAME", "BH_HOME", "BROWSER_HARNESS_HOME", "XDG_CONFIG_HOME", "BH_RUNTIME_DIR",
                "BH_TMP_DIR", "BROWSER_USE_API_KEY", "BROWSER_CDP_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(bs, "get_session_info", lambda key: {
        "cdp_url": "ws://127.0.0.1:47000/devtools/browser/x", "features": {"local": True}})
    from browser import supervisor as browser_supervisor

    class _Registry:
        def get_or_start(self, *a, **kw):
            return None

        def get(self, task_id):
            return None

    monkeypatch.setattr(browser_supervisor, "SUPERVISOR_REGISTRY", _Registry())
    monkeypatch.setattr("hermes_cli.config_effective.load_user_config_effective", lambda: {"browser": {}})
    monkeypatch.setattr("browser.session_cdp.resolve_cdp_override", lambda url: url)
    cli = tmp_path / "browser-harness"
    cli.write_text('#!/bin/sh\ncat > /dev/null\necho "{\\"home\\": \\"$HOME\\", \\"runtime\\": \\"$BH_RUNTIME_DIR\\", '
                   '\\"shared\\": \\"$BH_RUNTIME_DIR_SHARED\\", \\"name\\": \\"${BU_NAME:-default}\\"}"\n',
                   encoding="utf-8")
    cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(bu_cli, "_find_cli", lambda: [str(cli)])

    def drive(home: Path, session: str = "") -> dict:
        monkeypatch.setenv("HGNULL_HOME", str(home))
        result = json.loads(bu_cli.browser_exec("print(1)", session=session, task_id="t-sock"))
        assert result["success"] is True, result
        return json.loads(result["output"])

    return drive


@pytest.mark.platforms("posix")
@pytest.mark.parametrize(("profile", "session"), [("research-assistant-" * 6, ""), ("work", "n" * 64)])
def test_a_deep_home_or_long_session_gets_a_usable_profile_socket(harness_env, tmp_path, profile, session):
    from browser_harness import _unix, paths

    home = tmp_path / "profiles" / profile
    seen = harness_env(home, session)
    runtime = home.resolve() / "browser-harness" / "runtime"
    assert seen["runtime"] == str(runtime)
    assert seen["shared"] == "1"
    assert seen["name"] == (session or "default")

    paths.ensure_private_dir(runtime)
    endpoint = runtime / f"bu-{seen['name']}.sock"
    assert len(os.fsencode(endpoint)) > 107
    cwd = Path.cwd()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            _unix.bind(server, endpoint)
            assert endpoint.is_socket()
            server.listen(1)
            server.settimeout(5)
            with _unix.connect(endpoint, 5) as client, server.accept()[0] as peer:
                peer.settimeout(5)
                client.sendall(b"x")
                assert peer.recv(1) == b"x"
            assert Path.cwd() == cwd
    finally:
        endpoint.unlink(missing_ok=True)


def test_each_cli_profile_drives_its_own_harness_daemon(tmp_path, monkeypatch):
    """#149829: outside a served turn two ``hermes -p`` profiles resolved the same
    ``<harness home>/runtime/bu-default.pid``, so one profile's browser_exec drove the daemon the other
    left attached to its (real-profile, logged-in) browser."""
    monkeypatch.setattr(bs, "build_browser_env", lambda: {"HOME": str(tmp_path / "u")})
    seen = {}
    for name in ("work", "personal"):
        home = tmp_path / "profiles" / name
        home.mkdir(parents=True)
        monkeypatch.setenv("HGNULL_HOME", str(home))
        env = bu_cli._base_subprocess_env()
        seen[name] = (harness_dirs.daemon_identity(env), harness_dirs.harness_pid_file(env),
                      env.get("BH_TMP_DIR"))
    (work_id, work_pid, work_tmp), (personal_id, personal_pid, personal_tmp) = seen.values()
    assert work_id != personal_id and work_pid != personal_pid
    assert work_tmp and personal_tmp and work_tmp != personal_tmp  # screenshots and daemon logs too


@pytest.mark.platforms("posix")
def test_runtime_stays_private_under_the_selected_profile(tmp_path, monkeypatch):
    from browser_harness import paths

    profile = tmp_path / "active"
    monkeypatch.setenv("HGNULL_HOME", str(profile))
    # Neither a private XDG runtime root nor a shared root may claim profile state.
    private, shared, link = tmp_path / "private", tmp_path / "shared", tmp_path / "link"
    private.mkdir(mode=0o700)
    shared.mkdir()
    shared.chmod(0o755)
    link.symlink_to(private)
    expected = profile.resolve() / "browser-harness" / "runtime"
    for other in (private, shared, link, "relative/rt", tmp_path / "missing"):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(other))
        monkeypatch.setenv("BH_RUNTIME_DIR", str(other))
        assert paths.runtime_dir() == expected
        assert stat.S_IMODE(expected.stat().st_mode) == 0o700
    assert not list(shared.iterdir()) and not list(private.iterdir())
    assert not (tmp_path / "missing").exists()

    isolated = profile / "session"
    monkeypatch.setenv("BH_RUNTIME_DIR", str(isolated))
    assert paths.runtime_dir() == isolated.resolve()
    assert stat.S_IMODE(isolated.stat().st_mode) == 0o700


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("part", ["browser-harness", "browser-harness/runtime"])
def test_a_runtime_symlink_outside_the_profile_is_refused(tmp_path, monkeypatch, part):
    from browser_harness import paths

    profile, other = tmp_path / "active", tmp_path / "other"
    monkeypatch.setenv("HGNULL_HOME", str(profile))
    other.mkdir(mode=0o700)
    link = profile / part
    link.parent.mkdir(parents=True)
    link.symlink_to(other, target_is_directory=True)
    with pytest.raises(OSError, match="inside the active profile"):
        paths.runtime_dir()
    assert not list(other.iterdir())
