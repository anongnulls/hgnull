"""Private exports must not follow aliases or inherit permissive modes."""
import os
import stat

import pytest

from utils.private_output import open_private_text


def test_new_and_resumed_files(tmp_path):
    path = tmp_path / "events"
    with open_private_text(path, "x") as out:
        out.write("one\n")
    with pytest.raises(FileExistsError):
        open_private_text(path, "x")
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        path.chmod(0o644)
    with open_private_text(path) as out:
        out.write("two\n")
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == "one\ntwo\n"


@pytest.mark.parametrize("kind", [
    pytest.param("symlink", marks=pytest.mark.require_symlinks),
    "hardlink",
])
def test_aliases_refused(tmp_path, kind):
    target = tmp_path / "target"
    target.write_text("unchanged")
    link = tmp_path / "link"
    if kind == "symlink":
        link.symlink_to(target)
    else:
        link.hardlink_to(target)
    with pytest.raises(OSError), open_private_text(link) as out:
        out.write("bad")
    assert target.read_text() == "unchanged"
