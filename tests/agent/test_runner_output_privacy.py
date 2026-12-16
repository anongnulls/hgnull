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


def _signed_download():
    key_id = "AKIA" + "EXAMPLE0" * 2
    url = (
        "https://bucket.s3.example.test/download?X-Amz-Algorithm=AWS4-HMAC-SHA256"
        f"&X-Amz-Credential={key_id}%2F20240102%2Fus-west-2%2Fs3%2Faws4_request"
        "&X-Amz-Date=20240102T000000Z&X-Amz-Expires=300&X-Amz-SignedHeaders=host"
        "&X-Amz-Signature=" + "ab" * 32
    )
    return key_id, url


@pytest.mark.parametrize("interactive, opt_in", [(False, True), (True, False), (True, True)])
def test_private_sigv4_link_preserves_only_the_signing_id(monkeypatch, interactive, opt_in):
    import run_agent

    key_id, signed = _signed_download()
    monkeypatch.setattr(run_agent.sys.stdout, "isatty", lambda: interactive)
    text = (
        f"Download [here]({signed})\n"
        f"Standalone {key_id}\n"
        f"Other https://user:fixture-password@example.test/?api_key={key_id}\n"
        f"Unsigned {signed.split('&X-Amz-Signature=')[0]}\n"
        f"HTTP {signed.replace('https:', 'http:')}"
    )
    output = run_agent._display_response(text, show_private_links=opt_in)
    assert (signed in output) == (interactive and opt_in)
    assert output.count(key_id) == int(interactive and opt_in)
    assert "fixture-password" not in output
    if not interactive or not opt_in:
        assert "ab" * 32 not in output


def test_private_sigv4_link_still_obeys_exact_registered_values(monkeypatch):
    from agent import redact

    key_id, signed = _signed_download()
    monkeypatch.setattr(redact, "redact_secret_source_values", lambda text: text.replace(key_id, "***"))
    assert key_id not in redact.redact_for_private_terminal(signed)


@pytest.mark.parametrize("delimiter", ["", "`", "'", '"'])
def test_private_links_preserve_markdown_and_quote_boundaries(delimiter):
    from agent.redact import redact_for_egress, redact_for_private_terminal

    _, signed = _signed_download()
    login = "https://example.test/login?token=fixture-only-link"
    other = "https://user:fixture-password@example.test/path?api_key=fixture-only-api"
    text = "Download " + " and ".join(f"{delimiter}{item}{delimiter}" for item in (login, signed, other))
    strict = redact_for_egress(text, urls=True)
    visible = redact_for_private_terminal(text)
    for link in (login, signed):
        assert f"{delimiter}{link}{delimiter}" in visible
        assert link not in strict
    assert "fixture-password" not in visible + strict
    assert "fixture-only-api" not in visible + strict
    if delimiter:
        assert visible.count(delimiter) == text.count(delimiter)
