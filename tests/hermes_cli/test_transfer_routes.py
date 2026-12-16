"""``/api/ops/transfer/*``: a backup carried to a cloud agent as JSON chunks, then restored there.

The real routes on a FastAPI app; only the spawned ``hermes import`` is recorded, not run.
"""

import base64
import io
import zipfile

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from hermes_cli.web_routers import ops
    from hermes_cli.web_routers import transfer

    home = tmp_path / "hermes"
    home.mkdir()
    monkeypatch.setenv("HGNULL_HOME", str(home))
    spawned: list[list[str]] = []
    monkeypatch.setattr(ops, "_spawn_action", lambda argv, name, **kw: spawned.append(argv) or {"ok": True, "name": name})
    app = FastAPI()
    app.include_router(transfer.router)
    return TestClient(app), spawned


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("config.yaml", "display:\n  skin: ares\n")
    return buf.getvalue()


def _send(http, upload_id, offset, data: bytes):
    return http.post("/api/ops/transfer/chunk",
                     json={"upload_id": upload_id, "offset": offset, "data": base64.b64encode(data).decode()})


def test_chunks_assemble_the_archive_and_restore_keeps_the_host(client):
    http, spawned = client
    archive = _zip()
    first = _send(http, None, 0, archive[:10]).json()
    assert _send(http, first["upload_id"], 10, archive[10:]).json()["received"] == len(archive)
    # A retried chunk rewrites from its own offset; a gap names what the upload holds.
    assert _send(http, first["upload_id"], 10, archive[10:]).json()["received"] == len(archive)
    gap = _send(http, first["upload_id"], len(archive) + 5, b"x")
    assert gap.status_code == 409 and gap.json()["detail"]["received"] == len(archive)

    started = http.post("/api/ops/transfer/restore", json={"upload_id": first["upload_id"], "size": len(archive)})

    assert started.status_code == 200 and started.json()["name"] == "import"
    assert spawned[0][-4:] == ["--force", "--keep-host", "--messaging-off", "--routines-paused"]


def test_a_body_past_one_chunk_is_refused_before_it_is_read(client):
    http, _ = client
    from hermes_cli.web_routers.transfer import _BODY_MAX
    response = http.post("/api/ops/transfer/chunk", content=b"x" * (_BODY_MAX + 1),
                         headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_starting_an_upload_reclaims_abandoned_ones(client):
    """A canceled or failed transfer never reaches restore; the next upload drops its leftovers."""
    import os
    import time

    from hermes_cli.web_routers.transfer import _backups
    http, _ = client
    backups = _backups(None)
    backups.mkdir(parents=True, exist_ok=True)
    stale, live = backups / f"transfer-upload-{'a' * 24}.zip", backups / f"transfer-upload-{'b' * 24}.zip"
    stale.write_bytes(b"partial")
    live.write_bytes(b"in progress")
    two_hours_ago = time.time() - 7200
    os.utime(stale, (two_hours_ago, two_hours_ago))

    assert _send(http, None, 0, b"PK").status_code == 200

    assert not stale.exists() and live.exists()


def test_a_late_duplicate_chunk_never_cuts_off_the_chunks_after_it(client):
    """A dropped request can land after its retry and the next chunk: it must not truncate them."""
    http, _ = client
    archive = _zip()
    first = _send(http, None, 0, archive[:10]).json()
    assert _send(http, first["upload_id"], 10, archive[10:20]).json()["received"] == 20
    assert _send(http, first["upload_id"], 20, archive[20:]).json()["received"] == len(archive)

    late = _send(http, first["upload_id"], 10, archive[10:20])
    differing = _send(http, first["upload_id"], 10, b"x" * 10)

    assert late.status_code == 200 and late.json()["received"] == len(archive)
    assert differing.status_code == 409
    restored = http.post("/api/ops/transfer/restore", json={"upload_id": first["upload_id"], "size": len(archive)})
    assert restored.status_code == 200


@pytest.fixture(params=[
    pytest.param(False, id="ordinary"),
    pytest.param(True, id="symlink", marks=pytest.mark.require_symlinks),
])
def use_symlinks(request):
    return request.param


def test_backup_reads_do_not_follow_links_replaced_after_selection(client, use_symlinks):
    from fastapi import HTTPException
    from hermes_cli.web_routers import ops, transfer

    http, _ = client
    backups = transfer._backups(None)
    backups.mkdir()
    original = backups / "selected.zip"
    original.write_bytes(b"selected")
    other = backups.parent / "other.zip"
    other.write_bytes(b"other")
    response = http.get("/api/ops/backup/chunk", params={"archive": str(original), "offset": 1, "length": 3})
    assert response.status_code == 200 and base64.b64decode(response.json()["data"]) == b"ele"
    if use_symlinks:
        target = ops._dashboard_backup_path(str(original), None)
        original.unlink()
        original.symlink_to(other)
        with pytest.raises(HTTPException):
            transfer._read_chunk(target, 0, 4)
    assert http.get("/api/ops/backup/chunk", params={"archive": str(other)}).status_code == 403


def test_backup_download_supports_ranges_and_refuses_a_redirected_directory(client, use_symlinks):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hermes_cli.web_routers import ops, transfer

    app = FastAPI()
    app.include_router(ops.router)
    http = TestClient(app)
    backups = transfer._backups(None)
    backups.mkdir()
    original = backups / "safe.zip"
    original.write_bytes(b"selected")
    params = {"archive": str(original)}
    response = http.get("/api/ops/backup/download", params=params, headers={"Range": "bytes=1-3"})
    assert response.status_code == 206 and response.content == b"ele"
    if use_symlinks:
        moved = backups.rename(backups.with_name("elsewhere"))
        backups.symlink_to(moved, target_is_directory=True)
        assert http.get("/api/ops/backup/download", params=params).status_code == 403


@pytest.mark.require_symlinks
def test_transfer_refuses_replaced_upload(client):
    from hermes_cli.web_routers import transfer

    http, spawned = client
    first = _send(http, None, 0, b"PK").json()
    path = transfer._upload_path(None, first["upload_id"])
    replaced = path.rename(path.with_name("private.zip"))
    path.symlink_to(replaced)
    assert _send(http, first["upload_id"], 2, b"extra").status_code == 404
    assert http.post("/api/ops/transfer/restore", json={**first, "size": 2}).status_code == 404
    assert not spawned and replaced.read_bytes() == b"PK"


def test_import_respects_both_requested_and_resolved_managed_root(client, use_symlinks, monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hermes_cli.web_routers import ops

    _, spawned = client
    app = FastAPI()
    app.include_router(ops.router)
    http = TestClient(app)
    root = tmp_path / "managed"
    sibling = tmp_path / "managed-other"
    root.mkdir()
    sibling.mkdir()
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    good = root / "safe.zip"
    gone = sibling / "elsewhere.zip"
    good.write_bytes(_zip())
    gone.write_bytes(_zip())
    rejected = [gone, root / ".." / sibling.name / gone.name]
    if use_symlinks:
        (root / "link").symlink_to(sibling, target_is_directory=True)
        (root / "alias.zip").symlink_to(good)
        rejected.extend((root / "link" / gone.name, root / "alias.zip"))
    for path in rejected:
        response = http.post("/api/ops/import", json={"archive": str(path)})
        assert response.status_code in {400, 403}
    assert not spawned
    assert http.post("/api/ops/import", json={"archive": str(good)}).status_code == 200
    assert spawned == [["import", str(good.resolve())]]


def test_local_restore_checks_the_selected_file_before_dispatch(client, use_symlinks, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hermes_cli.web_routers import ops

    monkeypatch.delenv("HGNULL_DASHBOARD_FILES_ROOT", raising=False)
    _, spawned = client
    app = FastAPI()
    app.include_router(ops.router)
    http = TestClient(app)
    folder = tmp_path / "chosen"
    folder.mkdir()
    original = folder / "backup.ZIP"
    original.write_bytes(_zip())
    impostor = folder / "invalid.zip"
    impostor.write_bytes(b"not an archive")
    rejected = [impostor]
    if use_symlinks:
        local_link = folder / "alias.zip"
        local_link.symlink_to(original)
        outside = tmp_path / "chosen-other"
        outside.mkdir()
        other = outside / "backup.zip"
        other.write_bytes(_zip())
        external_link = folder / "external.zip"
        external_link.symlink_to(other)
        rejected.extend((local_link, external_link))
    for path in rejected:
        response = http.post("/api/ops/import", json={"archive": str(path)})
        assert response.status_code in {400, 403}
    assert not spawned
    assert http.post("/api/ops/import", json={"archive": str(original)}).status_code == 200
    assert spawned == [["import", str(original.resolve())]]
