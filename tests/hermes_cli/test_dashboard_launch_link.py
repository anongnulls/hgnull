"""No page the dashboard or ``hgnull serve`` answers without a credential carries the session token.

Any process that can open the loopback port can fetch ``GET /``: another OS account on the host, or a
networked container on Docker Desktop, whose connections reach host loopback through a VM proxy running
as the owner's own user. The browser instead receives the token through the one-use launch link
``hgnull dashboard`` prints (``/webapp/launch``), the same handoff the Webapp uses.
"""
import io
import os
import re
import sys
from contextlib import redirect_stdout
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from hermes_cli import web_server
from hermes_cli.web_routers import webapp

ORIGIN = "http://127.0.0.1:9119"


@pytest.fixture
def dashboard(monkeypatch, tmp_path):
    """The standalone loopback dashboard's app state, its token, and a built SPA."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><head></head><body>spa</body></html>", encoding="utf-8")
    monkeypatch.setattr(web_server, "WEB_DIST", dist)
    monkeypatch.delenv("HGNULL_SERVE_HEADLESS", raising=False)
    state = web_server.app.state
    for key, value in (("ui_surface", None), ("gateway_runner", None), ("auth_required", False),
                       ("bound_host", "127.0.0.1"), ("bound_port", urlsplit(ORIGIN).port),
                       ("webapp_window_tickets", {}),
                       ("withhold_session_token", False)):
        monkeypatch.setattr(state, key, value, raising=False)
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", "t" * 86)
    return state


def _spa(headless: bool, monkeypatch) -> TestClient:
    if headless:
        monkeypatch.setenv("HGNULL_SERVE_HEADLESS", "1")
    spa = FastAPI()
    web_server.mount_spa(spa)
    return TestClient(spa, base_url=ORIGIN)


@pytest.mark.parametrize("headless", [False, True], ids=["dashboard", "serve"])
@pytest.mark.parametrize("peer_uid", ["other-account", "owner-via-proxy"])
def test_an_unauthenticated_loopback_request_gets_no_session_token(dashboard, monkeypatch, headless, peer_uid):
    """Neither another account's connection nor one proxied in as the owner's uid (Docker Desktop)
    reads the token from any entry document."""
    uid = os.getuid() if peer_uid == "owner-via-proxy" else os.getuid() + 1  # windows-footgun: ok — test-only value
    monkeypatch.setattr(webapp, "loopback_peer_uid", lambda client, server: uid)
    client = _spa(headless, monkeypatch)
    for path in ("/", "/index.html", "/sessions"):
        page = client.get(path, headers={"accept": "text/html"})
        assert web_server._SESSION_TOKEN not in page.text, path
        assert "__HERMES_SESSION_TOKEN__" not in page.text, path


def test_serve_with_a_provisioned_token_serves_no_token_page(dashboard, monkeypatch):
    monkeypatch.setenv("HGNULL_DASHBOARD_SESSION_TOKEN", web_server._SESSION_TOKEN)
    page = _spa(True, monkeypatch).get("/")
    assert page.status_code == 404
    assert web_server._SESSION_TOKEN not in page.text


def test_hermes_serve_mounts_none_of_the_browser_handoff_routes(dashboard, monkeypatch):
    """A headless `hgnull serve` start records its own surface: its client holds a provisioned
    token, so no launch or window handoff exists there for anyone, the token holder included."""
    from hermes_cli import isolated_scope
    from tui_gateway import launch_profile_policy

    monkeypatch.setattr(web_server, "_build_uvicorn_server", lambda *a, **k: (object(), object()))
    monkeypatch.setattr(web_server, "_port_bind_conflict", lambda *a, **k: False)
    monkeypatch.setattr(web_server, "_run_serve", lambda *a, **k: None)
    monkeypatch.setattr(isolated_scope, "record_launch_scope", lambda **k: None)
    monkeypatch.setattr(launch_profile_policy, "activate_multi_profile_hosting_eagerly", lambda: None)
    monkeypatch.setattr("hermes_cli.nous_auth_keepalive.start_nous_auth_keepalive", lambda: None)
    monkeypatch.setattr(web_server, "_SSH_OWNER_NONCE", None)
    monkeypatch.setattr(webapp, "_peer_is_server_user", lambda request: True)
    for key in ("initial_profile", "loopback_companion"):
        monkeypatch.setattr(dashboard, key, getattr(dashboard, key, None), raising=False)
    web_server.start_server(host="127.0.0.1", port=0, open_browser=False, headless=True)

    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))
    token = {"X-Hgnull-Session-Token": web_server._SESSION_TOKEN}
    assert client.get("/webapp/launch").status_code == 404
    assert client.get("/webapp/window").status_code == 404
    assert client.post("/api/webapp/window-ticket", headers=token).status_code == 404
    assert _spend(client, webapp.mint_launch_ticket(dashboard)).status_code == 404
    assert client.get("/api/config", headers=token).status_code == 200  # the API itself still serves


def _ticket(link: str) -> str:
    return parse_qs(urlsplit(link).fragment)["ticket"][0]


def _spend(client: TestClient, ticket: str):
    return client.post("/webapp/window-session", headers={"Origin": ORIGIN, "X-Hgnull-Window-Ticket": ticket})


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _announced(state, out: io.StringIO, redirected: io.StringIO | None = None) -> str:
    """What the startup writes to the process's real stdout *out*. Importing the TUI gateway points
    ``sys.stdout`` at stderr: *redirected* stands in for that stream and must get no link."""
    from unittest import mock

    from hermes_cli.web_server_lifecycle import _announce_launch_link

    redirected = redirected if redirected is not None else io.StringIO()
    with mock.patch.object(sys, "__stdout__", out), redirect_stdout(redirected):
        _announce_launch_link(state, "127.0.0.1", 9119, False, "")
    assert "/webapp/launch" not in redirected.getvalue()
    return out.getvalue()


def _printed_link(state) -> str:
    printed = _announced(state, _Terminal())
    links = re.findall(r"http://\S+/webapp/launch#\S+", printed)
    assert len(links) == 1, printed
    return links[0]


def test_a_dashboard_started_without_a_terminal_writes_no_live_link(dashboard):
    """Service-manager output and pipes end up in logs: the start points at `hgnull dashboard` instead."""
    printed = _announced(dashboard, io.StringIO())
    assert "/webapp/launch" not in printed and "ticket" not in printed
    assert "hgnull dashboard" in printed
    assert dashboard.webapp_window_tickets == {}


def test_piped_stdout_gets_no_link_even_when_stderr_is_a_terminal(dashboard):
    """`hgnull dashboard | tee log`: the link would land in the log, and printing it on the terminal
    stderr instead (where ``sys.stdout`` points once the TUI gateway is imported) is not asked for."""
    printed = _announced(dashboard, io.StringIO(), redirected=_Terminal())
    assert "/webapp/launch" not in printed and "hgnull dashboard" in printed
    assert dashboard.webapp_window_tickets == {}


def test_a_terminal_stdout_gets_the_link_even_when_stderr_is_piped(dashboard):
    """`hgnull dashboard 2>log`: stdout is the terminal, so the link goes there and never to stderr."""
    printed = _announced(dashboard, _Terminal(), redirected=io.StringIO())
    assert len(re.findall(r"http://\S+/webapp/launch#\S+", printed)) == 1, printed


@pytest.mark.parametrize("stdout", ["missing", "closed"])
def test_a_missing_or_closed_stdout_is_not_interactive_and_does_not_abort_the_start(dashboard, stdout):
    from unittest import mock

    from hermes_cli.web_server_lifecycle import _announce_launch_link

    real = None
    if stdout == "closed":  # a real closed file: isatty() and writes raise ValueError
        real = open(os.devnull, "w", encoding="utf-8")
        real.close()
    redirected = _Terminal()
    with mock.patch.object(sys, "__stdout__", real), redirect_stdout(redirected):
        _announce_launch_link(dashboard, "127.0.0.1", 9119, False, "")
    assert "/webapp/launch" not in redirected.getvalue()
    assert dashboard.webapp_window_tickets == {}


@pytest.mark.parametrize("stdout", ["missing", "closed"])
def test_a_missing_or_closed_stdout_does_not_abort_the_reattach(dashboard, monkeypatch, stdout):
    import httpx
    from types import SimpleNamespace

    from gateway import host_rendezvous as hr
    from hermes_cli.main_dashboard import _open_attached_dashboard

    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))
    monkeypatch.setattr(hr, "read_token", lambda role: web_server._SESSION_TOKEN)
    monkeypatch.setattr(httpx, "post", lambda url, headers, **_: client.post(urlsplit(url).path, headers=headers))
    real = None
    if stdout == "closed":  # a real closed file: isatty() and writes raise ValueError
        real = open(os.devnull, "w", encoding="utf-8")
        real.close()
    monkeypatch.setattr(sys, "__stdout__", real)
    monkeypatch.setattr(sys, "stdout", real or io.StringIO())

    _open_attached_dashboard(SimpleNamespace(role="serve", port=urlsplit(ORIGIN).port), ORIGIN, f"{ORIGIN}/?profile=default", "default",
                             no_open=True)


def test_the_printed_launch_link_signs_one_tab_in_once(dashboard, monkeypatch):
    monkeypatch.setattr("gateway.webapp_listener._one_use_links_work", lambda: True)
    monkeypatch.setattr(webapp, "_peer_is_server_user", lambda request: True)
    link = _printed_link(dashboard)
    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))

    launch = client.get(urlsplit(link).path)
    assert launch.status_code == 200 and web_server._SESSION_TOKEN not in launch.text
    assert "hgnull dashboard" in launch.text

    spent = _spend(client, _ticket(link))
    assert spent.status_code == 200, spent.text
    assert spent.json() == {"ok": True}
    assert "HttpOnly" in spent.headers["set-cookie"]
    assert "SameSite=strict" in spent.headers["set-cookie"]
    from http.cookies import SimpleCookie
    token = SimpleCookie(spent.headers["set-cookie"])["hgnull_loopback_session"].value
    assert token == web_server._SESSION_TOKEN
    assert client.get("/api/config").status_code == 200
    assert _spend(client, _ticket(link)).status_code == 403  # one use


def test_another_accounts_connection_cannot_spend_the_launch_link(dashboard, monkeypatch):
    monkeypatch.setattr("gateway.webapp_listener._one_use_links_work", lambda: True)
    owner = {"is": False}
    monkeypatch.setattr(webapp, "_peer_is_server_user", lambda request: owner["is"])
    link = _printed_link(dashboard)
    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))

    assert _spend(client, _ticket(link)).status_code == 403
    owner["is"] = True
    assert _spend(client, _ticket(link)).status_code == 200  # the refusal did not burn it


# Runs the launch page's own script against the redemption answer the backend gave, as the browser does.
_RUN_LAUNCH_SCRIPT = r"""
const { runInNewContext } = require('node:vm');
const [html, answer] = [process.argv[1], process.argv[2]];
const script = html.match(/<script nonce="[^"]+">([\s\S]*?)<\/script>/)[1];
const saved = {}; let navigated = ''; let status = '';
runInNewContext(script, {
  URL, URLSearchParams, history: { replaceState() {} },
  location: { origin: 'http://127.0.0.1:9119', pathname: '/webapp/launch', hash: '#ticket=' + 'x'.repeat(43),
              replace(href) { navigated = href; } },
  fetch: async () => ({ ok: true, json: async () => JSON.parse(answer) }),
  sessionStorage: { setItem(key, value) { saved[key] = value; } },
  document: { getElementById() { return { set textContent(value) { status = value; } }; } },
});
setTimeout(() => console.log(JSON.stringify({ saved: Object.values(saved), navigated, status })), 50);
"""


def test_a_provisioned_token_of_any_form_survives_the_launch_handoff(dashboard, monkeypatch, tmp_path):
    """A token provisioned through HGNULL_DASHBOARD_SESSION_TOKEN (Nix ``sessionTokenFile``) need not
    look like a generated one: the backend accepts it, and the launch page must keep it too."""
    import json
    import shutil
    import subprocess

    from hermes_cli.web_server_session_token import resolve_session_token

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    token_file = tmp_path / "session-token"
    token_file.write_text("provisioned.token+of/another~length\n", encoding="utf-8")
    monkeypatch.setenv("HGNULL_DASHBOARD_SESSION_TOKEN", f"file:{token_file}")
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", resolve_session_token())
    monkeypatch.setattr(webapp, "_peer_is_server_user", lambda request: True)
    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))

    spent = _spend(client, webapp.mint_launch_ticket(dashboard))
    assert spent.status_code == 200, spent.text
    assert spent.json() == {"ok": True}
    assert "HttpOnly" in spent.headers["set-cookie"]
    assert "SameSite=strict" in spent.headers["set-cookie"]
    from http.cookies import SimpleCookie
    token = SimpleCookie(spent.headers["set-cookie"])["hgnull_loopback_session"].value
    assert token == "provisioned.token+of/another~length"
    assert token == web_server._SESSION_TOKEN
    assert client.get("/api/config").status_code == 200

    page = client.get("/webapp/launch").text
    ran = subprocess.run([node, "-e", _RUN_LAUNCH_SCRIPT, page, spent.text], capture_output=True, text=True,
                         timeout=30, check=True)
    browser = json.loads(ran.stdout)
    assert browser["saved"] == ["1"], browser
    assert browser["navigated"] == "http://127.0.0.1:9119/" and not browser["status"], browser


def test_a_second_hermes_dashboard_without_a_terminal_prints_no_live_link(dashboard, monkeypatch):
    """Reattaching from a pipe or service log writes no live link there: it points at a terminal run.
    (The terminal case runs the real CLI: ``tests/e2e/core/dashboard/test_dashboard_launch_cli.py``.)"""
    import httpx
    from types import SimpleNamespace

    from gateway import host_rendezvous as hr
    from hermes_cli.main_dashboard import _open_attached_dashboard

    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))
    monkeypatch.setattr(hr, "read_token", lambda role: web_server._SESSION_TOKEN)
    monkeypatch.setattr(httpx, "post", lambda url, headers, **_: client.post(urlsplit(url).path, headers=headers))
    real_stdout, redirected = io.StringIO(), _Terminal()  # piped; a terminal-looking sys.stdout must not count
    monkeypatch.setattr(sys, "__stdout__", real_stdout)
    monkeypatch.setattr(sys, "stdout", redirected)

    _open_attached_dashboard(SimpleNamespace(role="serve", port=urlsplit(ORIGIN).port), ORIGIN, f"{ORIGIN}/?profile=default", "default",
                             no_open=True)

    printed = redirected.getvalue() + real_stdout.getvalue()
    monkeypatch.undo()
    assert "/webapp/launch" not in printed and "hgnull dashboard" in printed


def test_the_reattach_link_opens_the_profile_and_signs_one_tab_in(dashboard, monkeypatch):
    """A second `hgnull dashboard` in a terminal prints a launch link at the running origin whose
    fragment carries its window ticket and the profile the page opens on."""
    import httpx
    from types import SimpleNamespace

    from gateway import host_rendezvous as hr
    from hermes_cli.main_dashboard import _open_attached_dashboard

    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))
    monkeypatch.setattr(hr, "read_token", lambda role: web_server._SESSION_TOKEN)
    monkeypatch.setattr(httpx, "post", lambda url, headers, **_: client.post(urlsplit(url).path, headers=headers))
    terminal = _Terminal()
    monkeypatch.setattr(sys, "__stdout__", terminal)

    _open_attached_dashboard(SimpleNamespace(role="serve", port=urlsplit(ORIGIN).port), ORIGIN, f"{ORIGIN}/?profile=work", "work",
                             no_open=True)

    links = re.findall(r"http://\S+/webapp/launch#\S+", terminal.getvalue())
    assert len(links) == 1, terminal.getvalue()
    link = urlsplit(links[0])
    assert f"{link.scheme}://{link.netloc}" == ORIGIN
    assert parse_qs(link.fragment)["query"] == ["?profile=work"]
    assert _spend(client, _ticket(links[0])).status_code == 200


def test_the_reattach_names_the_link_fallback_after_opening_a_browser(dashboard, monkeypatch, capsys):
    """The reattach opens its link through a user-only file page; a confined browser (Snap, Flatpak)
    may not read it while the launcher still reports success, so the user is told how to get a link."""
    import httpx
    from types import SimpleNamespace

    from gateway import host_rendezvous as hr
    from hermes_cli import webapp_launcher
    from hermes_cli.main_dashboard import _open_attached_dashboard

    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))
    monkeypatch.setattr(hr, "read_token", lambda role: web_server._SESSION_TOKEN)
    monkeypatch.setattr(httpx, "post", lambda url, headers, **_: client.post(urlsplit(url).path, headers=headers))
    monkeypatch.setattr(webapp_launcher, "_open_privately", lambda home, link: True)

    _open_attached_dashboard(SimpleNamespace(role="serve", port=urlsplit(ORIGIN).port), ORIGIN, f"{ORIGIN}/?profile=work", "work",
                             no_open=False)

    out = capsys.readouterr().out
    assert "Opened it in your browser." in out
    assert "hgnull dashboard --no-open" in out
    assert "/webapp/launch#" not in out


def test_local_dashboard_rejects_foreign_browser_contexts(dashboard):
    client = TestClient(web_server.app, base_url=ORIGIN, client=("127.0.0.1", 50020))
    for path in ("/api/dashboard/font", "/api/dashboard/themes", "/api/config/schema", "/api/status"):
        assert client.get(path).status_code == 401
    ticket = webapp.mint_printed_launch_ticket(dashboard)
    assert _spend(client, ticket).status_code == 200
    assert client.get("/api/dashboard/font").status_code == 200
    for path in ("/", "/webapp/launch", "/api/dashboard/font"):
        assert client.get(path, headers={"Host": "invalid.example"}).status_code == 400
        assert client.get(path, headers={"Origin": "https://invalid.example"}).status_code == 403
        assert client.get(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_local_dashboard_csp_allows_only_the_generated_bootstrap(dashboard, monkeypatch):
    from base64 import b64encode
    from hashlib import sha256

    page = _spa(False, monkeypatch).get("/")
    script = re.search(r"<script>(.+?)</script>", page.text, re.IGNORECASE | re.DOTALL).group(1)
    digest = b64encode(sha256(script.encode()).digest()).decode()
    script_policy = page.headers["content-security-policy"].split("script-src ")[1].split(";")[0]
    assert script_policy == f"'self' 'sha256-{digest}'"


def test_ready_fd_uses_a_pipe_and_closes_it(monkeypatch, tmp_path):
    import json
    from hermes_cli.web_server_lifecycle import write_ready_fd

    reader, writer = os.pipe()
    with os.fdopen(reader) as stream:
        monkeypatch.setenv("HGNULL_READY_FD", str(writer))
        assert write_ready_fd(ORIGIN, 9119)
        assert json.load(stream) == {"url": ORIGIN, "port": 9119}
        assert "HGNULL_READY_FD" not in os.environ

    target = tmp_path / "output"
    writer = os.open(target, os.O_CREAT | os.O_WRONLY, 0o600)
    monkeypatch.setenv("HGNULL_READY_FD", str(writer))
    assert not write_ready_fd(ORIGIN, 9119)
    assert target.stat().st_size == 0


def test_gated_listener_announces_the_login_page_without_a_ticket(dashboard, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    monkeypatch.setattr(dashboard, "auth_required", True)
    monkeypatch.setattr(dashboard, "serves_spa", True, raising=False)
    monkeypatch.setattr(web_server, "_best_effort", lambda *_: None)
    monkeypatch.setattr(web_server, "_start_parent_death_watchdog", lambda: None)
    monkeypatch.setattr(web_server, "_write_machine_sentinel_line", lambda *_: None)
    monkeypatch.setattr(web_server, "_announce_launch_link", lambda *_: pytest.fail("unexpected ticket"))
    monkeypatch.setattr(web_server, "is_desktop_owned_backend", lambda: False)

    async def start():
        web_server._on_server_started(
            SimpleNamespace(servers=[]), host="127.0.0.1", port=9119, headless=False,
            open_browser=False, isolated=True, initial_profile="", start_mcp_discovery_after_bind=False,
        )

    reader, writer = os.pipe()
    with os.fdopen(reader) as stream:
        monkeypatch.setenv("HGNULL_READY_FD", str(writer))
        asyncio.run(start())
        assert "HGNULL_READY_FD" not in os.environ
        assert json.load(stream) == {"url": ORIGIN + "/login", "port": 9119}
