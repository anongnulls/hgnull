"""The model picker shows subscription usage before the wall, without ever waiting on a usage API.

Usage windows come from the provider's API, so ``model.options`` must read them from cache and
refresh only on request, without blocking the picker.
"""

import threading
from datetime import datetime, timedelta, timezone, UTC

from agent import account_usage
from agent.account_usage import AccountUsageSnapshot, AccountUsageWindow
from agent.account_usage_cache import cached_account_usage
from hermes_cli.inventory import build_model_options_payload, load_picker_context
from tests.waiting import wait_until


def _snapshot(used: float) -> AccountUsageSnapshot:
    reset = datetime.now(UTC) + timedelta(hours=2)
    return AccountUsageSnapshot(
        provider="openrouter", source="test", fetched_at=datetime.now(UTC),
        windows=(AccountUsageWindow(label="Current session", used_percent=used, reset_at=reset),))


def test_picker_reads_cached_usage_and_refreshes_without_waiting(monkeypatch, tmp_path):
    # Supply the catalog entry locally so a cold, offline picker can discover the test provider.
    monkeypatch.setattr("agent.models_dev.fetch_models_dev", lambda *args, **kwargs: {
        "openrouter": {"env": ["OPENROUTER_API_KEY"], "models": {}},
    })
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=test-key-123\n", encoding="utf-8")
    release, called, answered = threading.Event(), threading.Event(), threading.Event()
    answers = iter([_snapshot(92.0)])

    def slow_usage_api(_base_url, _api_key):
        called.set()
        release.wait(30)
        answered.set()
        return next(answers)

    monkeypatch.setitem(account_usage._USAGE_FETCHERS, "openrouter", slow_usage_api)
    ctx = load_picker_context()

    # The usage API answers only after ``release``, so a picker that waited on it could not return
    # before ``answered``. No wall-clock bound: the picker's own cold work (catalogs, credential
    # probes such as ``gh auth token``) takes seconds on a loaded runner and is not this contract.
    first = next(r for r in build_model_options_payload(ctx)["providers"] if r["slug"] == "openrouter")
    assert not answered.is_set(), "the picker waited on the usage API"
    assert "usage" not in first, "nothing cached yet, so nothing to show"
    assert not called.is_set(), "opening the picker must not schedule a usage refresh"
    from hermes_cli.inventory import _apply_usage
    _apply_usage([first], refresh=True)
    assert called.wait(30), "an explicit refresh should update usage in the background"

    release.set()
    wait_until(lambda: cached_account_usage("openrouter") is not None, timeout=30,
               what="the background refresh cached the usage snapshot")

    row = next(r for r in build_model_options_payload(ctx)["providers"] if r["slug"] == "openrouter")
    (window,) = row["usage"]["windows"]
    assert window["label"] == "Current session" and window["used_percent"] == 92.0
    assert datetime.fromisoformat(window["resets_at"]) > datetime.now(UTC)
