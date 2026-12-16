"""Gateway CLI output must not echo enrollment inputs or another process's home."""

import io
import json
import urllib.error
from types import SimpleNamespace

import pytest

from hermes_cli import gateway_enroll, gateway_migrate_backends as backends
from hermes_cli import gateway_migrate_backends_apply as engine
from hermes_cli.gateway_migrate_backends_plan import BackendPlan


@pytest.fixture
def enrollment(monkeypatch, tmp_path):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setattr("hermes_cli.config.is_managed", lambda: False)
    monkeypatch.setattr("gateway.relay._resolve_relay_identity_token", lambda: "fixture-identity")
    writes = {}
    monkeypatch.setattr("hermes_cli.config.save_env_value", writes.__setitem__)
    monkeypatch.setattr(gateway_enroll, "_warn_if_secondary_multiplex_profile", lambda: False)
    args = SimpleNamespace(token="fixture-enroll", gateway_id="fixture-id",
                           connector_url="wss://relay.invalid/fixture-relay",
                           wake_url="https://relay.invalid/fixture-wake")
    return args, writes


def _reply(**kwargs):
    assert kwargs["access_token"] == "fixture-identity"
    assert kwargs["enrollment_token"] == "fixture-enroll"
    return dict(secret="fixture-minted", deliveryKey="fixture-delivery", tenant="fixture-tenant",
                gatewayId="fixture-gateway")


def test_enrollment_saves_credentials_and_urls_without_echoing_them(enrollment, monkeypatch, capsys):
    args, writes = enrollment
    monkeypatch.setattr(gateway_enroll, "_post_enroll", _reply)
    gateway_enroll.cmd_gateway_enroll(args)
    out = capsys.readouterr().out
    assert "Enrolled gateway" in out and "Saved the wake URL" in out
    assert "fixture-" not in out
    assert writes == {"GATEWAY_RELAY_ID": "fixture-gateway", "GATEWAY_RELAY_SECRET": "fixture-minted",
                      "GATEWAY_RELAY_DELIVERY_KEY": "fixture-delivery", "GATEWAY_RELAY_URL": args.connector_url,
                      "GATEWAY_RELAY_WAKE_URL": args.wake_url}


@pytest.mark.parametrize("stage", ["identity", "connector", "storage"])
def test_enrollment_errors_never_repeat_server_or_exception_details(stage, enrollment, monkeypatch, capsys):
    args, _ = enrollment

    def fail(*args):
        raise RuntimeError("fixture-private")

    def denied(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "fixture-error", {}, io.BytesIO(b'{"error":"fixture-body"}'))

    monkeypatch.setattr(gateway_enroll, "open_tls_or_loopback_url", denied)
    if stage == "identity":
        monkeypatch.setattr("gateway.relay._resolve_relay_identity_token", fail)
    elif stage == "storage":
        monkeypatch.setattr(gateway_enroll, "_post_enroll", _reply)
        monkeypatch.setattr("hermes_cli.config.save_env_value", fail)
    with pytest.raises(SystemExit) as exc:
        gateway_enroll.cmd_gateway_enroll(args)
    out = capsys.readouterr().out
    assert exc.value.code == 1 and "fixture-" not in out
    assert {"identity": "identity", "connector": "403", "storage": ".env"}[stage] in out


@pytest.mark.parametrize("as_json", [True, False])
def test_report_shows_ownership_without_foreign_process_data(monkeypatch, capsys, as_json):
    item = backends.BackendItem("manual", running=True, pid=42, this_home=False, hermes_home="/fixture-home",
                                argv=["hgnull", "serve", "--token", "fixture-argument"])
    monkeypatch.setattr(backends, "collect_backends", lambda: [item])
    backends.cmd_backends_report(SimpleNamespace(json=as_json))
    out = capsys.readouterr().out
    assert "fixture-" not in out
    if as_json:
        row, = json.loads(out)["backends"]
        assert row["this_home"] is False and row["hermes_home"] is None
        assert row["argv"][-1] == "<redacted>"
    else:
        assert "another HGNULL_HOME" in out
    assert item.hermes_home == "/fixture-home" and item.argv[-1] == "fixture-argument"


def test_replaced_backend_does_not_echo_user_supplied_fingerprint(capsys):
    value = "ab" * 16
    plan = BackendPlan(home="/example")
    status = engine._plan_changed(None, plan, value, as_json=True, detached=False)
    assert status == engine.EXIT_PLAN_CHANGED
    out = capsys.readouterr().out
    assert value not in out and json.loads(out)["plan_changed"] is True


def test_partition_returns_decisions_without_environment_paths(monkeypatch, tmp_path):
    from hermes_cli import update_fleet_scope as scope

    homes = {1: str(tmp_path), 2: "/fixture-private", 3: None}
    monkeypatch.setattr(scope, "gateway_pid_home", homes.get)
    owned, skipped = scope.partition_gateway_pids_by_scope(homes, {tmp_path.resolve()})
    assert owned == [1] and skipped == [(2, "foreign"), (3, None)]
    message = scope.describe_skipped_runtime("gateway", "PID 2", homes[2], checkout="/fixture-checkout")
    assert "another hgnull checkout" in message and "fixture-" not in message


def test_public_plan_lists_known_names_and_counts_other_settings(capsys):
    settings = {"HGNULL_DASHBOARD_BASIC_AUTH_USERNAME": "fixture-user", "HGNULL_DASHBOARD_fixture-private": "fixture-data"}
    plan = BackendPlan(home="/example", carry=settings, generate_secret=True)
    engine._plan_exit(plan, dry_run=True, as_json=True)
    out = capsys.readouterr().out
    public = json.loads(out)["plan"]
    assert public["copy_env_keys"] == ["HGNULL_DASHBOARD_BASIC_AUTH_USERNAME"]
    assert public["additional_env_key_count"] == 1 and public["generate_secret"] is True
    assert "fixture-" not in out and plan.carry == settings


def test_url_instructions_disclose_no_provider_or_unknown_manager_details(monkeypatch, tmp_path):
    from hermes_cli.gateway_migrate_backends_plan import secret_source_blocker

    monkeypatch.setenv("HGNULL_MANAGED", "fixture-unknown")
    host = SimpleNamespace(home=tmp_path, effective_config=lambda: {"secrets": {"fixture-provider": {"enabled": True}}})
    message = secret_source_blocker(host, address=("127.0.0.1", 9119))
    assert "fixture-" not in message and "http://127.0.0.1:9119" in message
    assert "managed configuration" in message and "config set" not in message
