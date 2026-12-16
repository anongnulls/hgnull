"""Private archive publication must be complete, exclusive, and recoverable."""

import errno
import os

import pytest


@pytest.mark.parametrize("failure", ["format", "profile"])
def test_failed_redaction_keeps_original_and_never_advertises_an_archive(tmp_path, monkeypatch, failure):
    from agent import redact
    from tools import results

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setattr(results, "_archive_backend", lambda: "local")
    body = "private fixture content " * 100

    def unavailable(*args, **kwargs):
        raise RuntimeError("fixture redaction failure")

    if failure == "format":
        monkeypatch.setattr(redact, "redact_sensitive_text", unavailable)
    else:
        monkeypatch.setattr(results, "redact_exact_values", unavailable)
    original = [{"role": "tool", "content": body}]
    shortened = [{"role": "tool", "content": "short"}]
    rows, written, reverted = results.archive_pruned_originals(original, shortened, "fixture")
    assert (rows, written, reverted) == (original, [], 1)

    def unexpected_write(*args, **kwargs):
        pytest.fail("No archive destination should receive a failed redaction")

    monkeypatch.setattr(results, "_persist_hosted", unexpected_write)
    monkeypatch.setattr(results, "_write_to_sandbox", unexpected_write)
    output = results.maybe_persist_tool_result(body, "test", "fixture", env=object(), threshold=1)
    assert "Full output could not be saved" in output
    assert "private fixture" not in output and "fixture redaction failure" not in output
    assert results.PERSISTED_OUTPUT_TAG not in output
    assert not list(tmp_path.rglob("*.txt"))


def _without_links(monkeypatch, failure):
    if failure == "missing":
        monkeypatch.delattr(os, "link", raising=False)
    else:
        def unsupported(*_args):
            raise OSError(errno.EOPNOTSUPP, "no hard links")

        monkeypatch.setattr(os, "link", unsupported, raising=False)


@pytest.mark.parametrize("failure", ["missing", "unsupported"])
def test_exclusive_publication_without_hard_links(tmp_path, monkeypatch, failure):
    from tools.private_output import write_private_bytes

    _without_links(monkeypatch, failure)
    folder = tmp_path / "archive"
    folder.mkdir()
    path = folder / "output"
    write_private_bytes(path, b"complete", exclusive=True)
    assert path.read_bytes() == b"complete"
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        write_private_bytes(path, b"replacement", exclusive=True)
    assert path.read_bytes() == b"complete"
    assert set(folder.iterdir()) == {path}


@pytest.mark.require_symlinks
@pytest.mark.parametrize("failure", ["missing", "unsupported"])
def test_exclusive_publication_without_hard_links_refuses_alias(tmp_path, monkeypatch, failure):
    from tools.private_output import write_private_bytes

    _without_links(monkeypatch, failure)
    folder = tmp_path / "archive"
    folder.mkdir()
    path = folder / "output"
    path.write_bytes(b"complete")
    alias = folder / "alias"
    alias.symlink_to(path)
    with pytest.raises(FileExistsError):
        write_private_bytes(alias, b"replacement", exclusive=True)
    assert alias.is_symlink() and path.read_bytes() == b"complete"
    assert set(folder.iterdir()) == {path, alias}


@pytest.mark.skipif(os.name == "nt", reason="Windows rename is already exclusive")
def test_no_exclusive_primitive_keeps_original(tmp_path, monkeypatch):
    from tools import results
    from utils import atomic_rename

    def unsupported(*args):
        raise OSError(errno.ENOSYS, "no atomic no-replace rename")

    _without_links(monkeypatch, "missing")
    monkeypatch.setattr(atomic_rename, "rename_noreplace", unsupported)
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    assert results._write_to_spillover("fixture", "output", exclusive=True) is None
    assert not list(results.get_spillover_dir().iterdir())
