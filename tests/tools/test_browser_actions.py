"""The browser tool accepts browser operations, never host programs."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from textwrap import dedent

import pytest

from tools import browser_use_cli as browser


@pytest.fixture
def calls(monkeypatch):
    launched = []

    def stub(command, payload, env, timeout):
        launched.append(payload)
        return subprocess.CompletedProcess(command, 0, "ok", "")

    monkeypatch.setattr(browser, "_find_cli", lambda: ["stub"])
    monkeypatch.setattr(browser, "_base_subprocess_env", dict)
    monkeypatch.setattr(browser, "_route_exec_current", lambda env, *args: (env, None, False, 0))
    monkeypatch.setattr(browser, "_run_cli_killing_process_group", stub)
    monkeypatch.setattr(browser, "_attach_vault_supervisor", lambda *_: None)
    monkeypatch.setattr(browser, "_record_driven_tab", lambda *_: None)
    monkeypatch.setattr(browser, "_own_harness_daemon", lambda *_: False)
    monkeypatch.setattr(browser, "_driven_daemons", {})
    monkeypatch.setattr("approval.gate.check_execute_code_guard", lambda *a, **kw: {"approved": True})
    monkeypatch.setattr("tools.browser_url_policy.hybrid_routes_locally", lambda url: False)
    monkeypatch.setattr("tools.browser_url_policy.evaluate_url_safety", lambda url, **kw: None)
    return launched


def test_common_guard_before_browser_setup(calls, monkeypatch):
    def deny(code, env_type, has_host_access, browser_actions):
        assert env_type == "local" and has_host_access and browser_actions
        return {"approved": False, "message": "denied by guard"}

    monkeypatch.setattr("approval.gate.check_execute_code_guard", deny)
    monkeypatch.setattr(browser, "_find_cli", lambda: pytest.fail("guard must precede browser setup"))
    assert "denied by guard" in json.loads(browser.browser_exec("print(page_info())"))["error"]
    assert calls == []


@pytest.mark.parametrize("code", [
    "import os", "print(open('note.txt'))", "import subprocess", "import socket",
    "print(page_info.__globals__)", "print(page_info(), file=out)", "capture_screenshot('note.txt')",
    "js('fetch(location.href)')", "cdp('Page.navigate')", "goto_url('file:///note.txt')",
    "new_tab('javascript:void(0)')", "new_tab('https://' + name)", "new_tab(f'https://{name}')",
    "page_info(); import os", "print((lambda: page_info())())",
    "print(1e500)", "print(-'invalid')", r"print('\ud800')", "click_at_xy(True, 0)",
])
def test_host_operations_rejected_before_launch(calls, code):
    assert "error" in json.loads(browser.browser_exec(code))
    assert calls == []


def test_actual_decoded_destination_is_checked_before_launch(calls, monkeypatch):
    checked = []

    def policy(url, **kw):
        checked.append(url)
        return {"error": "policy denied"}

    monkeypatch.setattr("tools.browser_url_policy.evaluate_url_safety", policy)
    result = json.loads(browser.browser_exec(r"new_tab('https:\x2f\x2fdenied.example/page')"))
    assert "policy denied" in result["error"]
    assert checked == ["https://denied.example/page"]
    assert calls == []


def test_browser_actions_only_reach_harness_as_data(calls):
    code = "# Visit a page\nnew_tab('https://example.test/'); wait_for_load(); print(page_info())"
    assert json.loads(browser.browser_exec(code))["success"]
    assert json.loads(calls[0])["actions"] == [
        ["new_tab", ["https://example.test/"], None],
        ["wait_for_load", [], None],
        ["page_info", [], []],
    ]


@pytest.mark.parametrize("matched", [True, False])
def test_selector_click_requires_a_match(matched, capsys):
    from unittest.mock import Mock
    from tools.browser_actions import parse_actions
    from tools.browser_use_shot import run_actions

    harness = Mock()
    harness.current_tab.return_value = {"url": "about:blank"}
    harness.recorder.ACTIONS = {"click"}
    harness.js.return_value = matched
    selector = 'button[data-label="save"]'
    actions = parse_actions(f"print(click({selector!r})); wait_for_load()")
    payload = {"actions": actions, "own_tab": False, "guard_private": True}
    if matched:
        run_actions(harness, payload)
        assert capsys.readouterr().out == "None\n"
        harness.recorder.observe.assert_called_once()
        harness.wait_for_load.assert_called_once()
    else:
        with pytest.raises(RuntimeError, match="element not found"):
            run_actions(harness, payload)
        assert capsys.readouterr().out == ""
        harness.recorder.observe.assert_not_called()
        harness.wait_for_load.assert_not_called()
    harness.js.assert_called_once()
    assert f"document.querySelector({json.dumps(selector)})" in harness.js.call_args.args[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_selector_click_script_clicks_only_the_matched_element():
    from unittest.mock import Mock
    from tools.browser_use_shot import run_actions

    harness = Mock()
    harness.current_tab.return_value = {"url": "about:blank"}
    harness.recorder.ACTIONS = set()
    harness.js.return_value = True
    run_actions(harness, {
        "actions": [["click", ['button[data-label="save"]'], None]],
        "own_tab": False,
        "guard_private": True,
    })
    harness.js.assert_called_once()
    expression = harness.js.call_args.args[0]
    script = """
        const results = [true, false].map(present => {
            let clicks = 0;
            const document = {
                querySelector(selector) {
                    if (selector !== 'button[data-label="save"]') throw Error("wrong selector");
                    return present ? {click() { clicks++; }} : null;
                }
            };
            const matched = """ + expression + """;
            return {matched, clicks};
        });
        console.log(JSON.stringify(results));
    """
    result = subprocess.run(
        [shutil.which("node"), "-"], input=script, text=True, capture_output=True, check=True, timeout=10,
    )
    present, missing = json.loads(result.stdout)
    assert present["matched"] is True and present["clicks"] == 1
    assert missing["matched"] is False and missing["clicks"] == 0


@pytest.mark.parametrize("operation", ["page_info", "ensure_real_tab", "click_at_xy", "click"])
def test_open_and_redirected_pages_are_checked_before_returning(operation, monkeypatch, capsys):
    from unittest.mock import Mock
    from tools.browser_use_shot import run_actions

    harness = Mock()
    harness.recorder.ACTIONS = {"click_at_xy", "click", "ensure_real_tab"}
    harness.js.return_value = True
    denied = {"url": "https://blocked.test/", "title": "not for output"}
    allowed = {"url": "https://allowed.test/"}
    clicks = {"click_at_xy": [1, 2], "click": ["button"]}
    harness.current_tab.side_effect = [allowed, denied] if operation in clicks else [denied]
    harness.ensure_real_tab.return_value = denied
    monkeypatch.setattr("tools.browser_url_policy.evaluate_url_safety",
                        lambda url, **kw: {"error": "blocked"} if url == denied["url"] else None)
    args = clicks.get(operation, [])
    with pytest.raises(ValueError, match="denied by policy"):
        run_actions(harness, {"actions": [[operation, args, []]], "own_tab": False, "guard_private": True})
    harness.page_info.assert_not_called()
    harness.recorder.observe.assert_not_called()
    assert capsys.readouterr().out == ""


def test_browser_grant_never_approves_python(monkeypatch):
    from approval import gate

    monkeypatch.setattr(gate, "_presence", lambda: (None, False, True, True))
    monkeypatch.setattr(gate, "_is_local_viewer_turn", lambda: False)
    monkeypatch.setattr(gate, "_unattended_contexts", lambda: [])
    monkeypatch.setattr(gate, "_yolo_active", lambda: False)
    monkeypatch.setattr(gate.approval_context, "_get_approval_mode", lambda: "ask")
    monkeypatch.setattr(gate, "is_approved", lambda session, pattern: pattern == "browser_exec")
    monkeypatch.setattr(gate, "_human_decision", lambda spec, **kw: {"approved": False})
    assert gate.check_execute_code_guard("page_info()", "local", browser_actions=True)["approved"]
    assert not gate.check_execute_code_guard("print(1)", "local")["approved"]


def test_failed_capture_is_not_returned_or_kept(tmp_path, monkeypatch, calls):
    saved = []

    def failed(command, payload, env, timeout):
        path = Path(json.loads(payload)["screenshot"])
        path.write_bytes(b"synthetic")
        saved.append(path)
        return subprocess.CompletedProcess(command, 1, str(path), "destination denied")

    monkeypatch.setattr(browser, "_base_subprocess_env", lambda: {"BH_TMP_DIR": str(tmp_path)})
    monkeypatch.setattr(browser, "_run_cli_killing_process_group", failed)
    result = json.loads(browser.browser_exec("print(capture_screenshot())"))
    assert not result["success"] and result["output"] == ""
    assert "screenshot_path" not in result
    assert len(saved) == 1 and not saved[0].parent.exists()


def test_dogfood_browser_examples_use_supported_actions():
    from tools.browser_actions import parse_actions

    root = Path(__file__).resolve().parents[2]
    skill = (root / "skills/software-development/dogfood/SKILL.md").read_text(encoding="utf-8")
    examples = re.findall(r"```python\n(.*?)```", skill, re.DOTALL)
    assert examples
    for example in examples:
        assert parse_actions(dedent(example))
