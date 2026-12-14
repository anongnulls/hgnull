"""Dashboard diagnostics stay isolated while other read-only checks run."""

import subprocess
import sys
import threading

import pytest

from hermes_cli import doctor, doctor_platform
from hermes_cli.doctor_report import Finding


@pytest.mark.parametrize("outcome", ["success", "failure", "timeout"])
def test_read_only_probe_overlaps_local_checks_and_reports_once(monkeypatch, capsys, outcome):
    started = threading.Event()
    checked = threading.Event()
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        assert kwargs["env"]["HGNULL_DISABLE_LAZY_INSTALLS"] == "1"
        started.set()
        assert checked.wait(5)
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, int(outcome == "failure"), stderr="fixture error")

    def local(should_fix):
        assert not should_fix
        assert started.wait(5)
        checked.set()
        return Finding(manual_issues=["local finding"])

    monkeypatch.setattr(doctor_platform.subprocess, "run", run)
    monkeypatch.setattr(doctor, "DOCTOR_CHECKS", (
        (None, doctor._check_web_dashboard_import), (None, local)))
    total = Finding()
    doctor._run_static_checks(False, total)
    output = capsys.readouterr().out
    assert calls == [[sys.executable, "-c", "import hermes_cli.web_server"]]
    assert output.count("Dashboard web surface") == 1
    assert total.manual_issues == ["local finding"]
    assert bool(total.issues) == (outcome != "success")
    assert {"success": "imports cleanly", "failure": "fixture error", "timeout": "timed out"}[outcome] in output


def test_repair_check_does_not_race_the_dashboard_probe(monkeypatch):
    order = []

    def local(should_fix):
        assert should_fix
        order.append("repair")
        return Finding()

    def run(cmd, **kwargs):
        order.append("probe")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(doctor_platform.subprocess, "run", run)
    monkeypatch.setattr(doctor, "DOCTOR_CHECKS", (
        (None, local), (None, doctor._check_web_dashboard_import)))
    doctor._run_static_checks(True, Finding())
    assert order == ["repair", "probe"]


def test_dashboard_helpers_do_not_import_gateway_transports():
    program = """
import sys
from gateway.platforms._shared import loopback_peer_uid
from gateway.platforms.api_server_profile_prefix import DEFAULT_PROFILE_HANDLE
assert 'gateway.platforms.base' not in sys.modules
assert 'gateway.session' not in sys.modules
from gateway.platforms import BasePlatformAdapter, MessageEvent, SendResult
from gateway.platforms import base, event
assert BasePlatformAdapter is base.BasePlatformAdapter
assert MessageEvent is event.MessageEvent
assert SendResult is base.SendResult
"""
    subprocess.run([sys.executable, "-c", program], check=True)
