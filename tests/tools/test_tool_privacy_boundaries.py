"""Regression checks for tool diagnostics, private files and parsing boundaries."""

import base64
import logging
import os
from pathlib import Path
import stat

import pytest


def test_oauth_config_comparison_is_local_and_tracks_changes(monkeypatch):
    from tools.mcp.auth.coordinator import _config_fingerprint

    first = _config_fingerprint({"scope": "read", "client_secret": "fixture-value"})
    assert first == _config_fingerprint({"client_secret": "fixture-value", "scope": "read"})
    assert first != _config_fingerprint({"client_secret": "another-value", "scope": "read"})
    monkeypatch.setattr("agent.fingerprints._PROCESS_KEY", bytes(32))
    assert first != _config_fingerprint({"scope": "read", "client_secret": "fixture-value"})


def test_mcp_recovery_log_omits_config_and_reason(caplog):
    from tools.mcp.connection import MCPServerTask

    task = object.__new__(MCPServerTask)
    task.name = "sensitive-server-label"
    task._suspect_reason = None
    with caplog.at_level(logging.WARNING):
        task.mark_suspect("sensitive-server-message")
    assert "connection marked suspect" in caplog.text
    assert "sensitive-server" not in caplog.text
    assert task._suspect_reason == "sensitive-server-message"


@pytest.mark.parametrize("exclusive", [True, False])
@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_private_spillover_redacts_registered_values(tmp_path, monkeypatch, exclusive):
    from tools import results

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setattr(results, "redact_exact_values", lambda s: s.replace("fixture-value", "[removed]"))
    path = Path(results._write_to_spillover("part:fixture-value", "example.txt", exclusive=exclusive))
    assert path.read_text() == "part:[removed]"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_svg_conversion_keeps_input_and_output_private(tmp_path, monkeypatch):
    from tools import vision_tools, vision_tools_image_prep

    def convert(source, dest):
        assert stat.S_IMODE(source.stat().st_mode) == 0o600
        assert source.parent == dest.parent
        assert stat.S_IMODE(source.parent.stat().st_mode) == 0o700
        dest.write_bytes(b"fixture")
        return True

    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(vision_tools, "_secure_cache_dir", lambda *_: cache)
    monkeypatch.setattr(vision_tools_image_prep, "_rasterize_svg_to_png", convert)
    converted = vision_tools_image_prep.rasterize_svg_data_url("data:image/svg+xml,<svg/>")
    assert converted == "data:image/png;base64," + base64.b64encode(b"fixture").decode()
    assert not list(cache.iterdir())


@pytest.mark.parametrize("alias", ["skills", ".hub", "lock.json"])
@pytest.mark.require_symlinks
def test_profile_hub_rejects_redirected_state(tmp_path, alias):
    from tools.skills_hub import HubLockFile

    entry = tmp_path / "profile" / "skills" / ".hub" / "lock.json"
    entry.parent.mkdir(parents=True)
    entry.write_text('{"installed":{"example":{}}}')
    assert "example" in HubLockFile(entry).load()["installed"]
    link = next(p for p in (entry, *entry.parents) if p.name == alias)
    other = tmp_path / "external"
    link.rename(other)
    link.symlink_to(other, target_is_directory=other.is_dir())
    assert HubLockFile(entry).load()["installed"] == {}


def test_search_tokens_preserve_semantics_on_long_inputs():
    from persistence.sqlite.conversation._store.search import _sanitize_fts5_query
    from tools.file_operations_search import SearchMixin

    assert _sanitize_fts5_query("ab_cd foo-bar.ts _name end_") == '"ab_cd" "foo-bar.ts" _name end_'
    assert _sanitize_fts5_query("0_" * 300).startswith('"0_')
    version = SearchMixin._RG_VERSION_RE
    assert version.search("ripgrep 14.2.0-rc.001a+local.1 (rev build)")
    assert not version.search("ripgrep 14.2.0-rc.001")
    assert not version.search("ripgrep 14.2.0-" + "--." * 5000 + "!")


def test_github_skill_does_not_read_or_expose_plaintext_credentials():
    skill = Path(__file__).resolve().parents[2] / "skills/software-development/github"
    assert not (skill / "scripts/git-credential-token.py").exists()
    for path in [skill / "scripts/gh-env.sh", *skill.rglob("*.md")]:
        text = path.read_text()
        assert "git-credential-token.py" not in text
        assert ".git-credentials" not in text
        assert "$GITHUB_TOKEN" not in text
        assert "gh auth token" not in text


@pytest.mark.require_symlinks
def test_private_cache_overwrite_does_not_follow_final_symlink(tmp_path, monkeypatch):
    from tools import results, vision_tools

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    folder = tmp_path / results.SPILLOVER_SUBDIR
    folder.mkdir(parents=True)
    original = tmp_path / "separate"
    original.write_bytes(b"untouched")
    target = folder / "result.txt"
    target.symlink_to(original)
    assert results._write_to_spillover("new-result", target.name) == str(target)
    assert target.read_text() == "new-result"
    assert original.read_bytes() == b"untouched"
    media = tmp_path / "image.png"
    media.symlink_to(original)
    vision_tools._write_private_bytes(media, b"new-image")
    assert media.read_bytes() == b"new-image"
    assert original.read_bytes() == b"untouched"


def test_map_errors_omit_location_and_provider_message(monkeypatch, capsys):
    import json
    import runpy
    from urllib import error, request

    maps = runpy.run_path("skills/productivity/maps/scripts/maps_client.py")

    def denied(req, **kwargs):
        raise error.HTTPError(req.full_url, 400, "fixture-location", {}, None)

    monkeypatch.setattr(request, "urlopen", denied)
    with pytest.raises(SystemExit):
        maps["http_get"]("https://maps.invalid", params={"q": "fixture-location"})
    result = json.loads(capsys.readouterr().out)
    assert "400" in result["error"]
    assert "fixture-location" not in result["error"]


@pytest.mark.require_symlinks
def test_profile_hub_accepts_a_configured_profile_link(tmp_path):
    from tools.skills_hub import HubLockFile

    entry = tmp_path / "home" / "skills" / ".hub" / "lock.json"
    entry.parent.mkdir(parents=True)
    entry.write_text('{"installed":{"example":{}}}')
    profile = tmp_path / "linked"
    profile.symlink_to(tmp_path / "home", target_is_directory=True)
    assert "example" in HubLockFile(profile / "skills" / ".hub" / "lock.json").load()["installed"]
