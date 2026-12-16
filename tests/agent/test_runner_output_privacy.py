"""Private links require both explicit consent and an interactive destination."""
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize("opt_in", [False, True])
def test_link_visibility_is_explicit_and_terminal_only(monkeypatch, capsys, interactive, opt_in):
    import run_agent
    from agent import legacy_cli

    answer = (
        "Visit https://app.example/login?token=fixture-only-link\n"
        "Download https://app.example/report?X-Amz-Signature=fixture-only-signature\n"
        "API https://app.example/query?api_key=fixture-only-api-key\n"
        "Auth https://app.example/sso?access_token=fixture-only-access\n"
        "User https://alice:fixture-only-password@app.example/path\n"
        "HTTP http://app.example/app?token=fixture-only-http\n"
        "Fragment ?token=fixture-only-fragment\n"
        "Bearer fixture-only-bearer"
    )
    result = {"completed": True, "api_calls": 1, "messages": [], "final_response": answer}

    def run(query):
        assert query == "fixture-only-query"
        return result

    monkeypatch.setattr(run_agent, "AIAgent", lambda **kw: SimpleNamespace(run_conversation=run))
    monkeypatch.setattr(run_agent.sys.stdout, "isatty", lambda: interactive)
    flags = ["--show-private-links"] if opt_in else []
    assert legacy_cli.main(["--query", "fixture-only-query", *flags], run=run_agent.main) == 0
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "fixture-only-query" not in output
    for value in ("bearer", "api-key", "access", "password", "http", "fragment"):
        assert "fixture-only-" + value not in output
    assert "Visit https://app.example/login" in output
    assert ("fixture-only-link" in output) == (interactive and opt_in)
    assert ("fixture-only-signature" in output) == (interactive and opt_in)


def test_picker_does_not_run_password_kdf(monkeypatch):
    from agent import fingerprints
    from agent.account_usage_cache import _identity_id_for

    def unexpected(*args, **kwargs):
        pytest.fail("the interactive usage picker must not do password stretching")

    monkeypatch.setattr(fingerprints, "persistent_digest", unexpected)
    rows = [SimpleNamespace(runtime_api_key=f"fixture-{i}") for i in range(20)]
    ids = [_identity_id_for("demo", row) for row in rows]
    assert len(set(ids)) == len(rows)
    assert _identity_id_for("demo", rows[0]) == ids[0]
    assert all(value.startswith("fp:") and len(value) == 35 for value in ids)
    assert _identity_id_for("demo", SimpleNamespace(runtime_api_key="", id="empty")) == "entry:empty"
