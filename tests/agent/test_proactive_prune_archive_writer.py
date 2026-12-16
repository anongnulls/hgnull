"""Failed exclusive archive writes clean up only the file they created."""

import errno
import tempfile
from unittest.mock import Mock, patch

import pytest

from tools.results import PRUNED_SUBDIR, _write_to_spillover


def test_failed_exclusive_write_removes_partial_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))

    create_temp = tempfile.NamedTemporaryFile

    def partial_write(**kwargs):
        handle = create_temp(**kwargs)
        write = handle.write

        def fail_after_prefix(data):
            write(data[:3])
            handle.flush()
            raise OSError(errno.ENOSPC, "synthetic disk full")

        handle.write = Mock(side_effect=fail_after_prefix)
        return handle

    with patch("tools.private_output.tempfile.NamedTemporaryFile", partial_write):
        assert _write_to_spillover("original", "partial.txt", PRUNED_SUBDIR, exclusive=True) is None
    assert list((tmp_path / PRUNED_SUBDIR).iterdir()) == []


def test_exclusive_open_collision_preserves_existing_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    existing = tmp_path / PRUNED_SUBDIR / "existing.txt"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"earlier original")

    assert _write_to_spillover("new original", existing.name, PRUNED_SUBDIR, exclusive=True) is None
    assert existing.read_bytes() == b"earlier original"


def test_forced_archive_redaction_covers_bearers_and_query_parameters(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    content = "Bearer fixture-private-text\nhttps://example.test/?access_token=fixture-private-text"
    result = _write_to_spillover(content, "archive.txt", PRUNED_SUBDIR, exclusive=True)
    assert result is not None
    archived = Path(result).read_text()
    assert "fixture-private-text" not in archived
    assert "example.test" in archived


@pytest.mark.require_symlinks
def test_private_result_refuses_symlinked_archive_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    other = tmp_path / "other"
    other.mkdir()
    folder = tmp_path / PRUNED_SUBDIR
    folder.parent.mkdir(parents=True)
    folder.symlink_to(other, target_is_directory=True)
    assert _write_to_spillover("example", "example.txt", PRUNED_SUBDIR, exclusive=True) is None
    assert not list(other.iterdir())
