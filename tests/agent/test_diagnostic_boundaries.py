"""Regression checks for private diagnostics."""


def test_key_redaction_handles_repeated_unmatched_armor():
    from agent.redact import _redact_private_key_blocks

    for label in ("RSA PRIVATE KEY", "PGP PRIVATE KEY BLOCK"):
        begin = f"-----BEGIN {label}-----"
        end = f"-----END {label}-----"
        assert _redact_private_key_blocks(begin * 300 + end + "ok") == "[REDACTED PRIVATE KEY]ok"
        assert _redact_private_key_blocks(begin * 300 + "-----END stray") == begin * 300 + "-----END stray"


def test_key_banner_withholds_prefix_and_suffix(capsys):
    from agent.agent_init import _print_key_banner

    _print_key_banner("private-head-private-tail", "provider")
    output = capsys.readouterr().out
    assert "provider" in output and "private" not in output and "tail" not in output


def test_endpoint_logs_withhold_paths_queries_and_userinfo():
    from agent.diagnostics import endpoint_label

    assert endpoint_label("https://name:demo@example.test/private?key=fixture") == "example.test"
    assert endpoint_label("https://[") == "(invalid)"
    assert endpoint_label(None) == "(unset)"


def test_dangerous_command_body_never_reaches_log(caplog):
    from agent.background_review import _bg_review_auto_deny

    assert _bg_review_auto_deny("mock private-command-text", "private-description") == "deny"
    assert "auto-denied" in caplog.text
    assert "private-command-text" not in caplog.text
    assert "private-description" not in caplog.text


def test_token_mask_never_keeps_credential_fragments():
    from agent.redact import _mask_token

    assert _mask_token("private-head-private-tail") == "***"
    assert _mask_token("sk-" + "private-head-private-tail") == "sk-...***"


def test_private_output_is_redacted_before_clipping(tmp_path):
    import json
    import os
    from agent.subagents.live_log import create_live_transcripts
    from agent.trajectory import save_trajectory

    url = "https://example.test/ok?access_token=private-head-private-tail"
    _, writers, _ = create_live_transcripts([{"goal": url}], home=tmp_path)
    writer = writers[0]
    writer.assistant_text("a" * 550 + " " + url)
    trajectory = tmp_path / "output.jsonl"
    save_trajectory([{"from": "user", "value": url}], "model", True, filename=str(trajectory))
    manifest = writer.path.parent / "manifest.json"
    assert json.loads(trajectory.read_text())["completed"]
    assert json.loads(manifest.read_text())["task_count"] == 1
    for path in (trajectory, manifest, writer.path):
        assert "private-head" not in path.read_text()
        if os.name == "posix":
            assert path.stat().st_mode & 0o077 == 0


def test_generated_bytes_stay_private_and_preserve_binary_content(tmp_path, monkeypatch):
    import os
    from agent.provider_media import save_bytes

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    result = save_bytes("images", b"fixture", prefix="output", extension="png")
    assert result.read_bytes() == b"fixture"
    if os.name == "posix":
        assert result.stat().st_mode & 0o077 == 0


def test_only_current_credentials_and_endpoints_authorize_resume():
    import hashlib
    from agent.credential_persistence import fingerprint_secret_value, matches_secret_fingerprint
    from agent.fingerprints import cache_digest, persistent_digest
    from agent.subagents.resumable import endpoint_identity, endpoint_matches

    value = "fixture"
    old = hashlib.sha256(b"fixture").hexdigest()
    new = fingerprint_secret_value(value)
    assert new != f"sha256:{old[:16]}"
    assert cache_digest("a", "bc") != cache_digest("ab", "c")
    assert persistent_digest(value, purpose="a") != persistent_digest(value, purpose="b")
    for fp in (new, f"sha256:{old[:16]}"):
        assert matches_secret_fingerprint(value, fp) == (fp == new)
        assert not matches_secret_fingerprint(value + "-", fp)
    for endpoint in (endpoint_identity("one", value), ("one", old)):
        assert endpoint_matches("one", value, endpoint) == (endpoint[1] != old)
        assert not endpoint_matches("two", value, endpoint)
        assert not endpoint_matches("one", value + "-", endpoint)


def test_fenced_board_rejects_ambiguous_paths(tmp_path, monkeypatch):
    from agent.delegation_context import DELEGATED_CHILD_ENV_MARKER, kanban_path_is_fenced

    root = tmp_path / "board"
    root.mkdir()
    monkeypatch.setenv(DELEGATED_CHILD_ENV_MARKER, str(root))
    assert kanban_path_is_fenced("task.db")
    assert kanban_path_is_fenced(root / "task.db")
    assert kanban_path_is_fenced(root / ".." / "task.db")
    assert not kanban_path_is_fenced(tmp_path / "other.db")


def test_launch_and_config_bindings_require_fresh_authorization_for_legacy_records(monkeypatch):
    import hashlib
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock

    import pytest
    from agent.credential_persistence import fingerprint_secret_value
    from gateway import session_persistence, session_policy, session_policy_credentials
    from gateway.config import Platform

    session = SimpleNamespace(session_id="test")
    source = SimpleNamespace(platform=Platform.LOCAL)
    monkeypatch.setattr(session_persistence, "authority_persistence", lambda authority: Mock())
    old = "sha256:" + hashlib.sha256(b"fixture").hexdigest()[:16]
    for fingerprint in (old, fingerprint_secret_value("fixture")):
        policy = SimpleNamespace(credential_ref="instance:test#" + fingerprint)
        monkeypatch.setattr(session_policy, "restore_policy", lambda _, row=policy: row)
        authority = SimpleNamespace(sessions={"test": SimpleNamespace(source=source)})
        with pytest.raises(session_policy.AuthorityRefusal):
            session_policy.rebind_launch_key(authority, session, "changed")
        if fingerprint == old:
            with pytest.raises(session_policy.AuthorityRefusal) as refusal:
                session_policy.rebind_launch_key(authority, session, "fixture")
            assert refusal.value.reason == "launch_credentials_unavailable"
            assert "/new" in refusal.value.detail
            assert not authority._local_launch_keys
        else:
            session_policy.rebind_launch_key(authority, session, "fixture")
        key = ("model", "api_key")
        ref = session_policy_credentials.PREFIX + json.dumps({"entries": [[key, fingerprint]]})
        assert session_policy_credentials.secrets_moved(ref, {key: "fixture"}, {"model"}) == (fingerprint == old)
        assert session_policy_credentials.secrets_moved(ref, {key: "changed"}, {"model"})


def test_existing_isolated_homes_stay_accessible(tmp_path):
    import hashlib
    from agent.isolation import resolve_provider_home, resolve_mcp_home

    name = "a" * 70
    legacy = name[:55] + "-" + hashlib.sha256(name.encode()).hexdigest()[:8]
    for resolve, category in ((resolve_provider_home, "providers"), (resolve_mcp_home, "mcp")):
        current = resolve(name, hermes_home=tmp_path, create=False).root
        previous = tmp_path / category / legacy
        assert current != previous
        previous.mkdir(parents=True)
        assert resolve(name, hermes_home=tmp_path, create=False).root == previous
        current.mkdir()
        assert resolve(name, hermes_home=tmp_path, create=False).root == current


def test_exclusive_reports_and_media_preserve_existing_files(tmp_path):
    import pytest
    from agent.curator import _write_file
    from tools.private_output import open_private_binary

    path = tmp_path / "existing"
    path.write_text("original")
    assert not _write_file(path, "report", lambda: "replacement")
    with pytest.raises(FileExistsError):
        with open_private_binary(path, exclusive=True) as staged:
            staged.write(b"replacement")
            assert path.read_text() == "original"
    assert path.read_text() == "original"
    partial = tmp_path / "partial"
    with pytest.raises(OSError):
        with open_private_binary(partial, exclusive=True) as output:
            output.write(b"incomplete")
            assert not partial.exists()
            raise OSError("test stream failure")
    assert not partial.exists()


def test_delegation_console_and_spinner_redact_before_clipping(capsys):
    from unittest.mock import Mock
    from agent.subagents.progress import _print_completion_line, _short

    url = "https://example.test/ok?access_token=private-head-private-tail"
    spinner = Mock()
    _print_completion_line(None, spinner, url)
    _print_completion_line(None, None, url)
    assert "private-head" not in spinner.print_above.call_args.args[0]
    assert "private-head" not in capsys.readouterr().out
    assert "private-head" not in _short(url, 50)


def test_image_provider_rejects_encoded_authorization_echo():
    import base64
    import pytest
    from plugins.image_gen.openrouter import _checked_image_data

    headers = {"Authorization": "Bearer synthetic-private-value"}
    for body in (b"synthetic-private-value", b"prefix synthetic-private-value suffix"):
        with pytest.raises(ValueError, match="Invalid inline image"):
            _checked_image_data(base64.b64encode(body).decode(), headers)
    assert _checked_image_data("YWJj\nZA==", headers) == "YWJjZA=="
