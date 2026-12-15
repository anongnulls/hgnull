"""Private state and diagnostic boundaries with disposable, local fixtures."""

import json
import os
import stat

import pytest


def test_external_fallback_keeps_profile_snapshots_separate(tmp_path, monkeypatch):
    from agent import secret_scope
    from gateway.platforms import _shared
    import hermes_constants

    monkeypatch.setattr(_shared, "_UNSCOPED_PROFILE_SECRETS", None)
    monkeypatch.setattr(secret_scope, "build_profile_secret_scope", lambda home: {"setting": home.name})
    for name in ("alpha", "beta"):
        monkeypatch.setattr(hermes_constants, "get_hermes_home", lambda: tmp_path / name)
        assert _shared._unscoped_profile_secrets()["setting"] == name


def test_pairing_rejects_non_leaf_platform(tmp_path, monkeypatch):
    from gateway import pairing

    monkeypatch.setattr(pairing, "PAIRING_DIR", tmp_path)
    store = pairing.PairingStore()
    for platform in ("../escape", "x/y", "x\\y", "x:drive"):
        with pytest.raises(ValueError):
            store._approved_path(platform)
        with pytest.raises(ValueError):
            store._pending_path(platform)


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_metadata_reads_refuse_symlink(tmp_path):
    from gateway import pairing, status, whatsapp_identity

    data = tmp_path / "data"
    link = tmp_path / "lid-mapping-123.json"
    link.symlink_to(data)
    data.write_text(json.dumps({"pid": 42}))
    assert status._read_json_file(data) == {"pid": 42}
    assert status._read_json_file(link) is None
    assert pairing._load_json_file(link) == {}
    data.write_text('"456"')
    assert whatsapp_identity._read_mapping(tmp_path, "123") == ""


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_audio_writers_make_outputs_private(tmp_path):
    from speech.synthesis.delivery import _write_wav_bytes_as
    from speech.synthesis.providers import _write_bytes

    wav = tmp_path / "test.wav"
    for write in (lambda: _write_wav_bytes_as(b"sample", str(wav)),
                  lambda: _write_bytes(str(wav), b"sample")):
        wav.touch()
        wav.chmod(0o644)
        write()
        assert wav.read_bytes() == b"sample"
        assert stat.S_IMODE(wav.stat().st_mode) == 0o600


def test_discovery_errors_do_not_log_connection_details(monkeypatch, caplog):
    import requests
    from browser.session_cdp import resolve_cdp_override

    def fail(*args, **kwargs):
        raise ValueError("fixture-private-value")

    monkeypatch.setattr(requests, "get", fail)
    uri = "http://example.invalid"
    assert resolve_cdp_override(uri) == uri
    assert "fixture-private-value" not in caplog.text
    assert "ValueError" in caplog.text


def test_obligation_identity_separates_fields():
    from gateway.delivery_ledger import compute_obligation_id

    assert compute_obligation_id("a|b", "c", "d") != compute_obligation_id("a", "b|c", "d")


def test_interpreter_scan_and_spoken_symbols():
    from cron.lifecycle_guard import _PIPE_TO_INTERPRETER
    from speech.synthesis.text_normalize import normalize_symbols_for_tts

    assert _PIPE_TO_INTERPRETER.search("data | & sudo bash")
    assert not _PIPE_TO_INTERPRETER.search("data |" + " " * 20000 + "sort")
    assert normalize_symbols_for_tts("A🌐🚀☀B") == "AB"


def test_bad_credentials_resolution_does_not_inherit_environment(monkeypatch):
    from agent import secret_scope
    from terminal_backends.sudo import _transform_sudo_command

    def unavailable(*args):
        raise RuntimeError("unavailable")

    monkeypatch.setenv("SUDO_PASSWORD", "unrelated-profile-placeholder")
    monkeypatch.setattr(secret_scope, "get_secret", unavailable)
    assert _transform_sudo_command("sudo true")[1] is None


@pytest.mark.asyncio
async def test_webhook_logs_only_counts(caplog):
    import logging
    from gateway.platforms.msgraph_webhook import MSGraphWebhookAdapter
    from gateway.platforms.webhook import WebhookAdapter

    with caplog.at_level(logging.DEBUG):
        args = ("private-recipient", "private-reply")
        await MSGraphWebhookAdapter.send(None, *args)
        await WebhookAdapter._deliver_to(None, {"deliver": "log"}, *args)
    assert "13 chars" in caplog.text
    assert all(value not in caplog.text for value in args)


def test_no_lock_created_by_probe(tmp_path):
    from gateway.status import is_gateway_runtime_lock_active

    path = tmp_path / "gateway.lock"
    assert not is_gateway_runtime_lock_active(path)
    assert not path.exists()


def test_mapping_paths_are_single_bounded_identifiers(tmp_path, monkeypatch):
    from gateway import whatsapp_identity

    def unexpected_read(path):
        pytest.fail("invalid identifier reached the filesystem")

    with monkeypatch.context() as patch:
        patch.setattr(whatsapp_identity, "read_metadata", unexpected_read)
        for invalid in ("", "../outside", "a/b", "a\\b", "123_reverse", "１２３", "lid-mapping-" * 5000):
            assert whatsapp_identity._read_mapping(tmp_path, invalid) == ""

    (tmp_path / "lid-mapping-123_reverse.json").write_text('"456"', encoding="utf-8-sig")
    assert whatsapp_identity._read_mapping(tmp_path, "123", reverse=True) == "456"
    assert whatsapp_identity._read_mapping(tmp_path, "123") == ""


def test_single_profile_routes_require_registered_home(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import hermes_constants
    from hermes_cli import profiles
    from gateway.platforms import api_server, webhook

    home = tmp_path / "worker"
    home.mkdir()
    (tmp_path / "other").mkdir()
    monkeypatch.setattr(hermes_constants, "get_hermes_home", lambda: home)
    monkeypatch.setattr(profiles, "_get_profiles_root", lambda: tmp_path)
    adapter = SimpleNamespace(gateway_runner=None)

    for module, cls in ((api_server, api_server.APIServerAdapter), (webhook, webhook.WebhookAdapter)):
        def resolve(name):
            request = SimpleNamespace(match_info={"profile": name})
            return cls._resolve_request_profile(adapter, request)

        assert resolve("worker") is None
        for rejected in ("other", "../worker", "other/../worker", "absent"):
            assert resolve(rejected) is module._PROFILE_REJECTED
        # A missing entry cannot be selected just by spelling the current home.
        home.rmdir()
        assert resolve("worker") is module._PROFILE_REJECTED
        home.mkdir()
