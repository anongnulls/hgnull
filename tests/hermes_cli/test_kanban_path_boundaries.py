"""Path boundaries for board data and per-task artifacts."""
import pytest

from hermes_cli import kanban_db as kb


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "boards-home"
    home.mkdir()
    monkeypatch.setenv("HGNULL_KANBAN_HOME", str(home))
    for key in ("BOARD", "DB", "ATTACHMENTS_ROOT", "LOGS_DIR"):
        monkeypatch.delenv(f"HGNULL_KANBAN_{key}", raising=False)
    return home


@pytest.mark.parametrize("task", ["../outside", "a/b", r"a\b", "C:log", "..", "", "/abs", "bad\n"])
def test_task_paths_require_one_id(home, task):
    for path in (kb.worker_log_path, kb.task_attachments_dir):
        with pytest.raises(ValueError):
            path(task, board="demo")


@pytest.mark.require_symlinks
def test_symlinked_task_files_are_not_opened(home, tmp_path):
    other = tmp_path / "fixture"
    other.write_text("external")
    log = kb.worker_log_path("t_1", board="demo")
    log.parent.mkdir(parents=True)
    log.symlink_to(other)
    assert kb.read_worker_log("t_1", board="demo") is None
    directory = kb.task_attachments_dir("t_2", board="demo")
    directory.parent.mkdir(parents=True)
    directory.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        kb.task_attachments_dir("t_2", board="demo")


@pytest.mark.require_symlinks
def test_board_metadata_does_not_follow_links(home, tmp_path):
    board = kb.board_dir("demo")
    board.parent.mkdir(parents=True)
    board.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        kb.write_board_metadata("demo")
    assert not (tmp_path / "board.json").exists()
    board.unlink()
    board.mkdir()
    (board / "board.json").symlink_to(tmp_path / "external")
    with pytest.raises(ValueError):
        kb.write_board_metadata("demo")
    assert not (tmp_path / "external").exists()


@pytest.mark.require_symlinks
def test_attachment_name_resolution(home):
    from hermes_cli.kanban_task_files import new_attachment

    directory = kb.task_attachments_dir("t_1", board="demo")
    directory.mkdir(parents=True)
    (directory / "file.txt").symlink_to(home / "missing")
    with new_attachment(directory, "file.txt") as (dest, out):
        out.write(b"hello")
    assert dest == directory / "file (1).txt"
    assert not (home / "missing").exists()


def test_attachment_name_rejects_drive_prefix():
    with pytest.raises(ValueError):
        kb._safe_attachment_name("C:file.txt")


def test_board_slug_has_only_ascii_filesystem_spellings(home):
    # Unicode lowercasing used to silently turn a Kelvin sign into ASCII k.
    assert kb.board_dir("  K-42_a ") == kb.boards_root() / "k-42_a"
    for alias in ("\N{KELVIN SIGN}-42_a", "k/42", "..", "_archived", "k" * 65):
        with pytest.raises(ValueError):
            kb.board_dir(alias)
    assert not kb.boards_root().exists()


@pytest.mark.require_symlinks
def test_rejected_default_metadata_does_not_hide_boards(home, tmp_path):
    kb.write_board_metadata("other", name="Other")
    metadata = kb.board_metadata_path("default")
    metadata.parent.mkdir(parents=True, exist_ok=True)
    missing = tmp_path / "missing"
    metadata.symlink_to(missing)
    assert [(b["slug"], b["name"]) for b in kb.list_boards()] == [
        ("default", "Default"), ("other", "Other"),
    ]
    with pytest.raises(ValueError):
        kb.write_board_metadata("default", name="Replacement")
    assert metadata.is_symlink() and not missing.exists()


@pytest.mark.require_symlinks
def test_rejected_selection_falls_back_without_redirecting_writes(home, tmp_path):
    selection = kb.current_board_path()
    selection.parent.mkdir(parents=True)
    missing = tmp_path / "missing"
    selection.symlink_to(missing)
    assert kb.get_current_board() == kb.DEFAULT_BOARD
    assert kb.kanban_db_path() == home / "kanban.db"
    with pytest.raises(ValueError):
        kb.set_current_board("other")
    assert selection.is_symlink() and not missing.exists()


def test_attachment_rollback_preserves_error_if_close_fails(home, monkeypatch):
    from hermes_cli.kanban_task_files import new_attachment

    directory = kb.task_attachments_dir("t_1", board="demo")
    with pytest.raises(RuntimeError, match="cancelled"):
        with new_attachment(directory, "upload") as (dest, stream):
            close = stream.close

            def failing_close():
                close()
                raise OSError("flush failure")

            monkeypatch.setattr(stream, "close", failing_close)
            stream.write(b"partial")
            raise RuntimeError("cancelled")
    assert not dest.exists()
