"""Run the SSH adapter's actual remote commands on a disposable filesystem."""

import os
import shlex
import stat
import subprocess
import sys

import pytest

from hermes_cli.ssh_workspace_fs import SshWorkspaceFs, SshWorkspaceFsError


pytestmark = pytest.mark.skipif(sys.platform not in {"darwin", "linux"}, reason="POSIX SSH target")


@pytest.fixture
def workspace(tmp_path):
    home = tmp_path.resolve()
    work = home / "work"
    work.mkdir()

    class LocalTransport:
        cwd = str(work)
        _remote_home = str(home)
        timeout = 10

        def execute(self, command, *, cwd, timeout, stdin_data):
            args = shlex.split(command)
            assert args[:4] == ["python3", "-I", "-S", "-c"]
            args[0] = sys.executable
            proc = subprocess.run(args, cwd=cwd, timeout=timeout, input=stdin_data,
                                  text=True, capture_output=True, check=False)
            return {"returncode": proc.returncode, "output": proc.stdout + proc.stderr}

    return SshWorkspaceFs(LocalTransport()), work


@pytest.mark.parametrize("leaf", [False, True])
def test_save_refuses_links_without_staging(workspace, leaf):
    fs, work = workspace
    outside = work.parent / "other"
    outside.mkdir()
    original = outside / "note"
    original.write_text("unchanged")
    (work / "alias").symlink_to(original if leaf else outside)
    stamp = outside.stat().st_mtime_ns
    with pytest.raises(SshWorkspaceFsError, match="EACCES"):
        fs.write_text("alias" if leaf else "alias/note", "update", max_bytes=100)
    assert original.read_text() == "unchanged"
    assert (work / "alias").is_symlink()
    assert outside.stat().st_mtime_ns == stamp


@pytest.mark.parametrize("name", ["~/.bashrc", "~/.ssh/config", ".env", "~/.hgnull/state.db"])
def test_save_checks_remote_home_and_sensitive_names(workspace, name):
    fs, work = workspace
    (work.parent / ".ssh").mkdir()
    (work.parent / ".hgnull").mkdir()
    with pytest.raises(SshWorkspaceFsError, match="EACCES"):
        fs.write_text(name, "update", max_bytes=100)


@pytest.mark.parametrize("mode", [0o644, 0o600, 0o750, 0o1755])
def test_save_preserves_only_ordinary_permissions(workspace, mode):
    fs, work = workspace
    path = work / "existing.txt"
    path.write_text("before")
    path.chmod(mode)
    fs.write_text(path.name, "after", max_bytes=10)
    assert path.read_text() == "after"
    assert stat.S_IMODE(path.stat().st_mode) == mode & 0o777


def test_save_and_rename(workspace):
    fs, work = workspace
    path = work / "file 'one'.txt"
    assert fs.write_text(path.name, "old", max_bytes=3) == (str(path), 3)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    text = "héllo\r\n"
    size = len(text.encode())
    with pytest.raises(SshWorkspaceFsError, match="EFBIG"):
        fs.write_text(path.name, text, max_bytes=size - 1)
    assert path.read_text() == "old"
    with path.open() as old:
        assert fs.write_text(path.name, text, max_bytes=size) == (str(path), size)
        assert old.read() == "old"
    dest = work / "new.txt"
    assert fs.rename(str(path), dest.name) == str(dest)
    assert dest.read_bytes() == text.encode()
    assert os.listdir(work) == [dest.name]
