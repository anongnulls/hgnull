"""The temporary filesystem must never determine publication permissions."""

from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent.provider_media import save_bytes
from hermes_cli.backup_restore import _default_new_file_mode, _extract_member_atomically
from utils import files


pytestmark = pytest.mark.platforms("posix")


def _assert_publication_modes(root: Path, expected: int) -> None:
    target = root / "state"
    files.atomic_write_text(target, "example")
    assert stat.S_IMODE(target.stat().st_mode) == expected

    media = save_bytes("generated/images", b"sample", prefix="image", extension="png")
    assert stat.S_IMODE(media.stat().st_mode) == expected & 0o660

    restored = root / "restored"
    existing = root / "existing"
    existing.write_bytes(b"before")
    existing.chmod(0o640)
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        archive.writestr("entry", b"restored")
        mode = _default_new_file_mode()
        for path in (restored, existing):
            _extract_member_atomically(archive, "entry", path, mode)
            assert path.read_bytes() == b"restored"
    assert stat.S_IMODE(restored.stat().st_mode) == expected
    assert stat.S_IMODE(existing.stat().st_mode) == 0o640


@pytest.fixture
def no_proc(monkeypatch, tmp_path):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setenv("HGNULL_MANAGED", "nixos")
    monkeypatch.setattr(files, "open", Mock(side_effect=FileNotFoundError), raising=False)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux POSIX ACLs")
@pytest.mark.parametrize("acl,mask,inherited,expected", [
    ("u::rwx,g::---,o::---", 0o002, 0o600, 0o664),
    ("u::rwx,g::rwx,o::rwx", 0o077, 0o666, 0o600),
])
def test_temporary_default_acl_cannot_override_umask(
    tmp_path, monkeypatch, no_proc, acl, mask, inherited, expected,
):
    setfacl = shutil.which("setfacl")
    if setfacl is None:
        pytest.skip("setfacl unavailable")
    temp = tmp_path / "temporary"
    temp.mkdir(mode=0o700)
    result = subprocess.run([setfacl, "-d", "-m", acl, str(temp)], capture_output=True)
    if result.returncode:
        pytest.skip("temporary filesystem lacks default ACL support")
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    original = os.umask(mask)
    try:
        # Establish that a file probe here would report the wrong permissions.
        with tempfile.TemporaryDirectory() as directory:
            probe = Path(directory) / "probe"
            probe.touch()
            assert stat.S_IMODE(probe.stat().st_mode) == inherited
        _assert_publication_modes(tmp_path, expected)
    finally:
        os.umask(original)


@pytest.mark.parametrize("failure", [
    FileNotFoundError(), subprocess.TimeoutExpired("umask", 2), subprocess.CalledProcessError(1, "umask"),
])
def test_unknown_umask_keeps_new_files_private(tmp_path, monkeypatch, no_proc, failure):
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=failure))
    assert files.default_new_file_mode() is None
    _assert_publication_modes(tmp_path, 0o600)


@pytest.mark.parametrize("output", [b"", b"00000", b"+002", b"0088", b"0022\n0002", b"u=rwx,g=rx,o=rx"])
def test_query_rejects_malformed_masks(no_proc, monkeypatch, output):
    result = subprocess.CompletedProcess([], 0, stdout=output)
    monkeypatch.setattr(subprocess, "run", Mock(return_value=result))
    assert files.default_new_file_mode() is None


def test_direct_mask_read_avoids_subprocess(monkeypatch):
    monkeypatch.setattr(files, "open", lambda *args: io.BytesIO(b"Name:\tfixture\nUmask:\t0027\n"), raising=False)
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError))
    assert files.default_new_file_mode() == 0o640
