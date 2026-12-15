"""Shared loopback handoff responses for the dashboard's startup and API servers."""

from __future__ import annotations

import json
import secrets
from typing import Literal

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from hermes_cli.dashboard_auth.prefix import prefix_from_request
from hermes_cli.dashboard_headers import LOOPBACK_COOKIE_NAME, WINDOW_TICKET_HEADER


def window_session(request: Request, token: str) -> JSONResponse:
    """Issue a cookie after the caller validates and consumes a one-use ticket."""
    resp = JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})
    resp.set_cookie(
        key=LOOPBACK_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path=prefix_from_request(request) or "/",
    )
    return resp


# Both handoff pages keep only a tab-scoped readiness marker for launch-session.ts.
# The HttpOnly cookie is the credential. Neither JavaScript nor the destination URL needs it.
_LAUNCH_SCRIPT = r"""
const basePath = __BASE_PATH__;
const params = new URLSearchParams(location.hash.slice(1));
history.replaceState(null, '', location.pathname);
const ticket = params.get('ticket') || '';
const show = message => { document.getElementById('status').textContent = message; };
const fail = () => show('This launch link was already used or has expired. Run __COMMAND__ again for a new one.');
if (!/^[A-Za-z0-9_-]{43,128}$/.test(ticket)) {
  fail();
} else {
  fetch(`${basePath}/webapp/window-session`, {
    method: 'POST', credentials: 'same-origin', headers: {'__WINDOW_TICKET_HEADER__': ticket}
  }).then(response => {
    if (!response.ok) throw new Error();
    try {
      sessionStorage.setItem(`hgnull.webapp.ready.v1:${JSON.stringify([location.origin, basePath])}`, '1');
    } catch {
      show('This tab cannot remember the sign-in. Allow site data for this '
        + 'address, then run __COMMAND__ again.');
      return;
    }
    const page = params.get('page') === 'models' ? 'models' : '';
    const target = new URL(`${basePath}/${page}`, location.origin);
    target.search = params.get('query') || '';
    location.replace(target.href);
  }).catch(fail);
}
"""


def _handoff_page(request: Request, status: str, script: str) -> HTMLResponse:
    """Credential-free, uncached page whose only script is *script* (``__BASE_PATH__`` bound)."""
    prefix = prefix_from_request(request)
    nonce = secrets.token_urlsafe(16)
    script = script.replace("__WINDOW_TICKET_HEADER__", WINDOW_TICKET_HEADER)
    script = script.replace("__BASE_PATH__", json.dumps(prefix).replace("</", "<\\/"))
    return HTMLResponse(
        '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
        '<meta name="color-scheme" content="dark light">'
        '<title>Opening dashboard</title>'
        f'<style nonce="{nonce}">'
        'body{margin:0;padding:24px;border:0;background:#ffffff;color:#141414;'
        'font-family:ui-sans-serif,system-ui,-apple-system,sans-serif}'
        '::selection{background:#000000;color:#ffffff}'
        '@media(prefers-color-scheme:dark){body{background:#000000;color:#ebebeb}'
        '::selection{background:#ffffff;color:#000000}}'
        '</style>'
        f'<p id="status">{status}</p>'
        f'<script nonce="{nonce}">{script}</script>',
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
            ),
        },
    )


def launch_page(request: Request, command: Literal["hgnull dashboard", "hgnull webapp"] = "hgnull dashboard") -> HTMLResponse:
    """Exchange the fragment ticket and navigate without carrying it into the app."""
    return _handoff_page(request, "Opening the dashboard…", _LAUNCH_SCRIPT.replace("__COMMAND__", command))


# No credential appears in this public page or in its URL. The fragment
# names a transient channel; the authorized parent mints a one-use ticket.
_WINDOW_SCRIPT = r"""
const basePath = __BASE_PATH__;
const params = new URLSearchParams(location.hash.slice(1));
history.replaceState(null, '', location.pathname);
const id = params.get('channel') || '';
const status = document.getElementById('status');
if (!/^[a-f0-9-]{36}$/.test(id)) {
  status.textContent = 'Open this window from a signed-in tab.';
} else {
  const channel = new BroadcastChannel(`hermes.webapp.window:${id}`);
  let receiving = false;
  let finished = false;
  const controller = new AbortController();
  const fail = message => {
    if (finished) return;
    finished = true;
    controller.abort();
    status.textContent = message;
    channel.postMessage({type: 'error'});
    channel.close();
    clearTimeout(timeout);
  };
  const timeout = setTimeout(() => fail('This window link expired. Open a new window from the original tab.'), 30000);
  channel.onmessage = async event => {
    if (receiving) return;
    if (event.data?.error) { fail(event.data.error); return; }
    const ticket = event.data?.ticket;
    if (typeof ticket !== 'string' || !/^[A-Za-z0-9_-]{43,128}$/.test(ticket)) return;
    receiving = true;
    try {
      const response = await fetch(`${basePath}/webapp/window-session`, {
        method: 'POST', credentials: 'same-origin',
        headers: {'__WINDOW_TICKET_HEADER__': ticket}, signal: controller.signal
      });
      if (!response.ok) throw new Error('Window authorization expired. Open a new window from the original tab.');
      if (finished) return;
      sessionStorage.setItem(`hgnull.webapp.ready.v1:${JSON.stringify([location.origin, basePath])}`, '1');
      const target = new URL(`${basePath}/`, location.origin);
      target.search = params.get('query') || '';
      target.hash = params.get('route') || '/';
      channel.postMessage({type: 'done'});
      finished = true;
      clearTimeout(timeout);
      channel.close();
      location.replace(target.href);
    } catch (error) { fail(error.message || 'Could not authorize this window. Open it again from the original tab.'); }
  };
  channel.postMessage({type: 'ready'});
}
"""


def child_window_page(request: Request) -> HTMLResponse:
    return _handoff_page(request, "Authorizing this window…", _WINDOW_SCRIPT)
