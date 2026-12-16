"""Profile-backed A2A ownership on POSIX and Windows, with no external transport."""

import json
import os

import pytest

from gateway.config import PlatformConfig
from plugins.platforms.a2a import adapter, protocol, security


@pytest.fixture
def send(monkeypatch, tmp_path):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    settings = {"A2A_PEER_TOKENS": "alice:fixture-one,bob:fixture-two", "A2A_TRUSTED_PEERS": "alice,bob"}
    monkeypatch.setattr(security, "_startup_env", lambda name: settings.get(name, ""))

    def submit(ctx, peer="alice"):
        # A fresh adapter must recover the context's owner from disk.
        service = adapter.A2AAdapter(PlatformConfig(enabled=True))
        monkeypatch.setattr(service, "_forward_to_profile", lambda *a, **kw: ("reply", protocol.STATE_COMPLETED))
        message = protocol.text_message(protocol.ROLE_USER, "request", context_id=ctx)
        task, _ = service._prepare_task({"message": message}, peer, agent={"local": False})
        return task["contextId"], task["status"]["state"]

    return submit


@pytest.mark.parametrize("requested", ["", "explicit-id"])
def test_named_peer_admission_and_reopen(send, tmp_path, requested):
    ctx, state = send(requested)
    assert ctx and (not requested or ctx == requested)
    assert state == protocol.STATE_COMPLETED
    assert protocol.context_owner(ctx) == "alice"
    assert send(ctx, "bob")[1] == protocol.STATE_REJECTED
    assert send(ctx)[1] == protocol.STATE_COMPLETED
    assert [row["text"] for row in protocol.load_conversation(ctx)] == ["request", "reply"] * 2
    audit = (tmp_path / "a2a_audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(row)["direction"] for row in audit] == ["inbound", "outbound"] * 2


@pytest.mark.parametrize("requested", ["", "explicit-id"])
def test_unwritable_ownership_refuses_admission(send, monkeypatch, requested):
    def deny(*args):
        raise PermissionError("fixture")

    monkeypatch.setattr(protocol, "private_log_opener", deny)
    ctx, state = send(requested)
    assert state == protocol.STATE_REJECTED
    assert protocol.context_owner(ctx) is None


def test_private_log_rejects_nonfiles_and_hardlinks(send, tmp_path):
    destination = protocol._conv_path("linked")
    destination.parent.mkdir()
    target = tmp_path / "outside.log"
    original = b'{"role":"user","text":"private"}\n'
    target.write_bytes(original)
    destination.hardlink_to(target)
    protocol._conv_path("directory").mkdir()

    for ctx in ("linked", "directory"):
        assert send(ctx)[1] == protocol.STATE_REJECTED
        assert protocol.load_conversation(ctx) == []
        with pytest.raises(OSError):
            protocol.stamp_owner(ctx, "peer")
    assert target.read_bytes() == original


def test_log_directory_alias_refuses_read_and_write(send, tmp_path):
    target = tmp_path / "other"
    target.mkdir()
    directory = tmp_path / "a2a_conversations"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(directory))
    else:
        directory.symlink_to(target, target_is_directory=True)
    file = target / "alias.jsonl"
    original = b'{"owner":"alice","context_id":"alias"}\n{"role":"user","text":"private"}\n'
    file.write_bytes(original)
    assert send("alias")[1] == protocol.STATE_REJECTED
    assert protocol.load_conversation("alias") == []
    with pytest.raises(OSError):
        protocol.stamp_owner("alias", "peer")
    assert file.read_bytes() == original


def test_windows_log_rejects_reserved_components(tmp_path):
    from pathlib import PureWindowsPath

    from plugins.platforms.a2a.windows_storage import open_log

    for name in ("../entry", "sub/../entry", "sub/NUL.txt", "entry:stream"):
        with pytest.raises(OSError, match="Reserved"):
            open_log(tmp_path, PureWindowsPath(name), os.O_RDONLY, append=False)


def test_windows_log_requires_security_support(monkeypatch, tmp_path):
    from hermes_cli import windows_ssh_runtime
    from plugins.platforms.a2a.windows_storage import open_log

    def missing():
        raise ImportError("fixture")

    monkeypatch.setattr(windows_ssh_runtime, "_win32", missing)
    destination = tmp_path / "entry"
    with pytest.raises(OSError, match="security support unavailable"):
        open_log(tmp_path, destination.relative_to(tmp_path), os.O_APPEND, append=True)
    assert not destination.exists()
