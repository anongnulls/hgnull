"""Shared HTML renderer for loopback and web OAuth callback pages.

Every browser-based sign-in callback (provider PKCE/DPoP, Codex/OpenRouter
loopback, MCP OAuth, and remote gateway connections) lands the user on a
short-lived tab. This module renders one self-contained, script-free page
matching the hgnull pure monochrome visual language (light + dark
via ``prefers-color-scheme``) and attaches strict no-referrer / no-store / CSP
headers so callback query parameters (``code`` / ``state``) never leak.
"""

from __future__ import annotations

import html
from http.server import BaseHTTPRequestHandler

_VALID_STATUSES = frozenset({"success", "canceled", "error"})

CALLBACK_SECURITY_HEADERS: dict[str, str] = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; "
        "style-src 'unsafe-inline'; "
        "font-src 'self'; "
        "img-src data:; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    ),
}

_STYLESHEET = """\
:root {
  color-scheme: light dark;
  --bg: #ffffff;
  --bg-subtle: #f5f5f5;
  --fg-strong: #000000;
  --fg: #141414;
  --muted: #525252;
  --pill-bg: rgba(0, 0, 0, 0.07);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #000000;
    --bg-subtle: #0d0d0d;
    --fg-strong: #ffffff;
    --fg: #ebebeb;
    --muted: #b0b0b0;
    --pill-bg: rgba(255, 255, 255, 0.10);
  }
}
*, *::before, *::after { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  min-height: 100%;
  background: var(--bg);
  color: var(--fg);
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}
body {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
}
.card {
  width: 100%;
  max-width: 440px;
  background: var(--bg-subtle);
  border: 0;
  border-radius: 0;
  padding: 28px 30px 22px;
  position: relative;
  overflow-wrap: anywhere;
  text-align: center;
}
h1 {
  margin: 0;
  font-weight: 700;
  font-size: clamp(24px, 4vw, 28px);
  line-height: 1.15;
  letter-spacing: -0.02em;
  color: var(--fg-strong);
}
p.subtitle {
  margin: 10px auto 0;
  max-width: 340px;
  font-weight: 400;
  font-size: 14px;
  line-height: 1.5;
  color: var(--muted);
  text-wrap: balance;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  margin-top: 16px;
  padding: 5px 12px;
  border-radius: 0;
  background: var(--pill-bg);
  border: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--fg);
}
.status-error .pill { background: var(--fg-strong); color: var(--bg); }
.status-canceled .pill { color: var(--muted); }
::selection { background: var(--fg-strong); color: var(--bg); }
@media (max-width: 420px) {
  .card { padding: 24px 20px 18px; }
}"""


def _normalize_status(status: str) -> str:
    return status if status in _VALID_STATUSES else "error"


def render_oauth_callback_page(
    *,
    heading: str,
    subtitle: str = "You can close this tab and return to the app.",
    status: str = "success",
    pill: str | None = None,
    title: str | None = None,
) -> str:
    """Render the self-contained monochrome OAuth callback page for hgnull."""
    safe_status = _normalize_status(status)
    safe_heading = html.escape(heading, quote=True)
    safe_subtitle = html.escape(subtitle, quote=True)
    safe_title = html.escape(title or f"{heading.rstrip('.')}", quote=True)
    pill_html = ""
    if pill and pill.strip():
        safe_pill = html.escape(pill.strip(), quote=True)
        pill_html = (
            '<div class="pill">'
            f"<span>{safe_pill}</span>"
            "</div>"
        )
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f"<title>{safe_title}</title>\n"
        f"<style>{_STYLESHEET}</style>\n"
        "</head>\n"
        "<body>\n"
        f'<main class="card status-{safe_status}" role="status" aria-live="polite">\n'
        f"<h1>{safe_heading}</h1>\n"
        f'<p class="subtitle">{safe_subtitle}</p>\n'
        f"{pill_html}\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def render_provider_callback_page(
    display_name: str,
    *,
    error: str | None = None,
    title_override: str | None = None,
) -> str:
    """Render a provider loopback callback page (success / canceled / error)."""
    label = (display_name or "Provider").strip() or "Provider"
    if error == "access_denied":
        return render_oauth_callback_page(
            heading="Sign-in canceled.",
            subtitle="You can close this tab and try again from the app.",
            status="canceled",
            pill=label,
            title=title_override or f"{label} sign-in canceled",
        )
    if error:
        return render_oauth_callback_page(
            heading="Sign-in did not complete.",
            subtitle="Return to the app for details and try again.",
            status="error",
            pill=label,
            title=title_override or f"{label} authorization failed",
        )
    return render_oauth_callback_page(
        heading="Authorization received.",
        subtitle="Return to the app to confirm sign-in completed. You can close this tab.",
        status="success",
        pill=label,
        title=title_override or f"{label} authorization received",
    )


def send_callback_html(
    handler: BaseHTTPRequestHandler,
    body: str,
    *,
    status: int = 200,
) -> None:
    """Write a complete UTF-8 HTML callback response with standard security headers."""
    payload = body.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    for key, value in CALLBACK_SECURITY_HEADERS.items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(payload)
