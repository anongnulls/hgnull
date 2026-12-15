"""Diagnostic and exported data must not expose credentials."""
import json
import logging
from types import SimpleNamespace

import pytest


def test_bad_resolution_logs_reason_only(caplog, monkeypatch):
    from utils import url_safety

    def fail(_):
        raise ValueError("fixture-resolution-details")

    monkeypatch.setattr(url_safety, "_getaddrinfo", fail)
    with caplog.at_level(logging.DEBUG, logger="utils.url_safety"):
        for check in (url_safety.is_safe_url, url_safety.is_always_blocked_url):
            assert not check("https://fixture-name.invalid/?key=fixture-value")
    assert "URL safety check error" in caplog.text
    assert "fixture-" not in caplog.text


def test_batch_tombstone_redacts_prompt_and_metadata(tmp_path):
    from batch_runner import _append_jsonl

    path = tmp_path / "batch.jsonl"
    row = {
        "discarded": "no_reasoning",
        "prompt": "api_key=fixture-opaque-value",
        "metadata": {"source": "password=fixture-opaque-value"},
    }
    _append_jsonl(path, row)
    entry = json.loads(path.read_text())
    assert entry["discarded"] == "no_reasoning"
    assert "fixture-opaque-value" not in json.dumps(entry)


@pytest.mark.parametrize("base, expected", [
    ("https://ollama.com/v1", False),
    ("https://api.ollama.com/v1", False),
    ("https://ollama.com.invalid/v1", True),
    ("http://localhost:11434/ollama.com", True),
])
def test_cloud_compatibility_checks_host_only(base, expected):
    from run_agent import AIAgent

    backend = SimpleNamespace(model="glm", provider="ollama", _base_url_lower=base)
    assert AIAgent._is_ollama_glm_backend(backend) is expected


def test_profile_ids_are_whole_components(tmp_path, monkeypatch):
    from hermes_cli import profiles

    monkeypatch.setattr(profiles, "_get_profiles_root", lambda: tmp_path)
    for name in ("../profile", r"group\id", "C:name", "group/id"):
        with pytest.raises(ValueError):
            profiles.get_profile_dir(name)
    for validate in (profiles.validate_alias_name, profiles.validate_profile_name):
        with pytest.raises(ValueError):
            validate("alias\n")
    assert profiles.get_profile_dir("Demo-2") == tmp_path / "demo-2"
