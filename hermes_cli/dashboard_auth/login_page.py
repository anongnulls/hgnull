"""Server-rendered /login page (no React, no SPA bundle, no injected token).

Providers come from the registry; an OAuth provider renders an anchor to
``/auth/login?provider=<name>``, a ``supports_password`` provider renders a
credential form wired by :data:`_PASSWORD_FORM_SCRIPT`. Uses local system
and monospace fonts with pure monochrome styling (zero external font requests).

The ``class="provider-btn"`` anchor is test-stable: the suite extracts its
href to walk the OAuth flow.
"""
from __future__ import annotations

import html
from urllib.parse import quote, urlencode

from hermes_cli.dashboard_auth import list_interactive_providers, list_session_providers

# Single curly braces are ``str.format`` placeholders; CSS curlies are doubled.
_LOGIN_HTML_TEMPLATE = """\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in</title>
<style>
  :root {{
    color-scheme: dark light;
    --background-base: #000000;
    --background: #000000;
    --bg-subtle: #0d0d0d;
    --midground: #ffffff;
    --foreground: #ebebeb;
    --fg-secondary: #b0b0b0;
    --fg-muted: #787878;
  }}
  @media (prefers-color-scheme: light) {{
    :root {{
      --background-base: #ffffff;
      --background: #ffffff;
      --bg-subtle: #f5f5f5;
      --midground: #000000;
      --foreground: #141414;
      --fg-secondary: #525252;
      --fg-muted: #737373;
    }}
  }}

  *, *::before, *::after {{ box-sizing: border-box; }}

  html, body {{
    margin: 0;
    padding: 0;
    min-height: 100%;
    background: var(--background-base);
    color: var(--foreground);
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    font-size: 16px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
    -moz-osx-font-smoothing: grayscale;
  }}

  /* Layout: vertically center on tall screens, top-anchor on short. */
  body {{
    display: grid;
    place-items: center;
    padding: clamp(1.5rem, 6vh, 6rem) 1.25rem;
  }}

  main {{
    width: 100%;
    max-width: 26rem;
    position: relative;
  }}

  .card {{
    position: relative;
    padding: 2.25rem 2rem 2rem;
    background: var(--background-base);
  }}

  h1 {{
    margin: 0 0 0.4rem;
    font-weight: 700;
    font-size: 1.75rem;
    letter-spacing: 0.02em;
    color: var(--midground);
  }}

  .subtitle {{
    margin: 0 0 1.75rem;
    color: var(--fg-secondary);
    font-size: 0.95rem;
  }}

  .provider-list {{
    display: grid;
    gap: 0.75rem;
  }}

  /* High-contrast inverted primary button. */
  .provider-btn {{
    display: block;
    width: 100%;
    box-sizing: border-box;
    padding: 0.95rem 1rem;
    text-align: center;
    background: var(--midground);
    color: var(--background-base);
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    font-weight: 700;
    font-size: 0.78rem;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    text-decoration: none;
    border: 0;
    border-radius: 0;
    cursor: pointer;
  }}
  .provider-btn:hover {{
    opacity: 0.9;
  }}
  .provider-btn:focus-visible {{
    outline: none;
    text-decoration: underline;
    text-underline-offset: 0.25em;
  }}

  .provider-form {{
    display: grid;
    gap: 0.75rem;
    text-align: left;
  }}
  .form-title {{
    font-weight: 600;
    font-size: 0.72rem;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--fg-secondary);
  }}
  .field {{
    display: grid;
    gap: 0.3rem;
  }}
  .field-label {{
    font-size: 0.72rem;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--fg-muted);
  }}
  .field-input {{
    width: 100%;
    box-sizing: border-box;
    padding: 0.7rem 0.8rem;
    background: var(--bg-subtle);
    color: var(--foreground);
    border: 0;
    border-radius: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    font-size: 0.95rem;
  }}
  .field-input:focus-visible {{
    outline: none;
    background: var(--midground);
    color: var(--background-base);
  }}
  .form-error {{
    background: var(--midground);
    color: var(--background-base);
    padding: 0.4rem 0.65rem;
    font-size: 0.82rem;
    font-weight: 600;
    letter-spacing: 0.02em;
  }}
  .provider-form .provider-btn {{
    margin-top: 0.25rem;
  }}

  footer {{
    margin-top: 1.75rem;
    text-align: center;
    color: var(--fg-muted);
    font-size: 0.75rem;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    line-height: 1.7;
  }}
  ::selection {{
    background: var(--midground);
    color: var(--background-base);
  }}
</style>
</head>
<body>
<main>
  <div class="card">
    <h1>Sign in</h1>
    <p class="subtitle">Choose a sign-in method to continue.</p>
    <div class="provider-list">
{provider_buttons}
    </div>
  </div>
  <footer>
    Sign-in required for network access
  </footer>
</main>
{password_script}
</body>
</html>
"""

_NOTICE_HTML_TEMPLATE = """\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {
    --background-base: #000000;
    --midground: #ffffff;
    --foreground: #ebebeb;
    color-scheme: dark light;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --background-base: #ffffff;
      --midground: #000000;
      --foreground: #141414;
    }
  }
  *, *::before, *::after { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; min-height: 100%;
    background: var(--background-base);
    color: var(--foreground);
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    font-size: 16px; line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }
  body {
    display: grid; place-items: center;
    padding: clamp(1.5rem, 6vh, 6rem) 1.25rem;
  }
  main {
    width: 100%; max-width: 32rem;
    padding: 2.25rem 2rem;
    background: var(--background-base);
  }
  h1 {
    margin: 0 0 1rem;
    font-weight: 600; font-size: 1.5rem;
    letter-spacing: 0.05em; text-transform: uppercase;
    color: var(--midground);
  }
  p { margin: 0 0 1rem; }
  code {
    background: var(--midground);
    color: var(--background-base);
    padding: 0.1em 0.35em;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 0.9em;
  }
  a { color: var(--midground); }
</style>
</head>
<body>
<main>
<h1>{heading}</h1>
{body}
</main>
</body>
</html>
"""


def _render_notice_html(*, title: str, heading: str, body: str) -> str:
    """Render a notice-only page in the login design system (literal CSS braces, no ``str.format``)."""
    return (
        _NOTICE_HTML_TEMPLATE
        .replace("{title}", title)
        .replace("{heading}", heading)
        .replace("{body}", body)
    )


_EMPTY_HTML = _render_notice_html(
    title="Sign-in unavailable",
    heading="Sign-in unavailable",
    body=(
        "<p>This dashboard is bound to a non-loopback host but no authentication\n"
        "providers are available.</p>\n"
        "<p>Configure the bundled username and password provider or an OAuth provider.</p>\n"
        "<p>For auth-free local use, bind to <code>127.0.0.1</code> and connect through\n"
        "an SSH tunnel or Tailscale.</p>"
    ),
)

# Token-gated deployment (every registered provider is provisioned-credential-only):
# there is nothing to click, so the page explains the credential channel instead of
# rendering an empty options list. {provider_names} / {note} are pre-escaped HTML.
_TOKEN_MODE_HTML = _render_notice_html(
    title="Token-gated dashboard",
    heading="Token-gated dashboard",
    body=(
        "<p>This deployment authenticates with a provisioned credential\n"
        "({provider_names}), not a browser sign-in.</p>\n"
        "<p>{note}</p>"
    ),
)

# Local browsers obtain a session by opening a one-use launch link.
_PRIVATE_LAUNCH_HTML = _render_notice_html(
    title="Open the web app",
    heading="Open the web app",
    body=(
        "<p>Run <code>hgnull webapp</code> on this computer to open a private launch link.</p>\n"
        "<p>To sign in over the network, bind the web app to a non-loopback address "
        "or set <code>webapp.public_url</code>.</p>"
    ),
)

_PRIVATE_DASHBOARD_LAUNCH_HTML = _render_notice_html(
    title="Open the dashboard",
    heading="Open the dashboard",
    body=(
        "<p>Run <code>hgnull dashboard</code> in a terminal on this computer "
        "and open the one-time link in this tab.</p>"
    ),
)


def render_private_launch_html(surface: str = "webapp") -> str:
    """Return the notice-only HTML for ``GET /login`` on a loopback Webapp or dashboard."""
    return _PRIVATE_DASHBOARD_LAUNCH_HTML if surface == "dashboard" else _PRIVATE_LAUNCH_HTML


# A repeat of a native sign-in's completed ``/auth/callback`` (``completed_callbacks``): the browser
# step is done, so the tab points back to the app instead of the provider's invalid_grant error. It
# claims no sign-in: the app has yet to redeem its one-time code at ``/auth/native/token``.
_NATIVE_SIGN_IN_DONE_HTML = _render_notice_html(
    title="Return to the app",
    heading="You can return to the app",
    body=(
        "<p>This browser step is already done.</p>\n"
        "<p>You can close this tab and return to the app.</p>"
    ),
)


def render_native_sign_in_done_html() -> str:
    """Return the notice-only HTML for a repeated native sign-in callback."""
    return _NATIVE_SIGN_IN_DONE_HTML


# Emitted ONLY when a ``supports_password`` provider is listed, so OAuth-only
# login pages stay script-free. Plain string (not ``str.format``): braces are
# literal. One delegated submit handler covers every form; the provider name
# comes from the form's ``data-provider`` attribute.
#
# Reverse-proxy prefix support: the script reads ``data-prefix`` from the
# ``<main>`` element (set by :func:`render_login_html`) and prepends it
# to the POST target and the post-login landing path so the login flow
# works behind ``X-Forwarded-Prefix`` proxies.
_PASSWORD_FORM_SCRIPT = """\
<script>
(function () {
  var mainEl = document.querySelector('main');
  var prefix = (mainEl && mainEl.getAttribute('data-prefix')) || '';
  function handle(form) {
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var err = form.querySelector('.form-error');
      var btn = form.querySelector('button[type=submit]');
      if (err) { err.hidden = true; err.textContent = ''; }
      if (btn) { btn.disabled = true; }
      var body = {
        provider: form.getAttribute('data-provider') || '',
        username: (form.querySelector('input[name=username]') || {}).value || '',
        password: (form.querySelector('input[name=password]') || {}).value || '',
        next: (form.querySelector('input[name=next]') || {}).value || ''
      };
      fetch(prefix + '/auth/password-login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        credentials: 'same-origin'
      }).then(function (resp) {
        if (resp.ok) {
          return resp.json().then(function (data) {
            window.location.assign((data && data.next) || (prefix + '/'));
          });
        }
        var msg = resp.status === 429
          ? 'Too many attempts. Please wait and try again.'
          : (resp.status === 401 ? 'Invalid username or password.'
                                 : 'Sign-in failed. Please try again.');
        if (err) { err.textContent = msg; err.hidden = false; }
        if (btn) { btn.disabled = false; }
      }).catch(function () {
        if (err) { err.textContent = 'Network error. Please try again.'; err.hidden = false; }
        if (btn) { btn.disabled = false; }
      });
    });
  }
  var forms = document.querySelectorAll('form.provider-form');
  for (var i = 0; i < forms.length; i++) { handle(forms[i]); }
})();
</script>
"""


def render_login_html(*, next_path: str = "", prefix: str = "") -> str:
    """Return the full HTML for ``GET /login``.

    ``next_path`` is threaded into each provider button/form so the OAuth round
    trip carries it end-to-end. The caller validates it same-origin; it is
    HTML-escaped here as defence in depth.

    ``prefix`` — when set, the path prefix from ``X-Forwarded-Prefix``
    (e.g. ``"/hermes"``). Prepended to all auth URLs so the login page
    works behind a reverse proxy that mounts the dashboard at a
    sub-path. Empty string (default) means no prefix — bare-root
    deploys are unaffected.
    """
    providers = list_session_providers()
    if not providers:
        return _EMPTY_HTML
    # URL-encode then HTML-escape, matching the gate's ``_safe_next_target``
    # shape so a round-tripped value is byte-identical.
    next_qs = f"&next={html.escape(quote(next_path, safe=''), quote=True)}" if next_path else ""
    interactive = list_interactive_providers()
    if not interactive:
        # A deployment authenticated by a provisioned credential (e.g. the
        # session-token provider): there is nothing to click. Say so instead of
        # rendering a page with no sign-in options.
        names = ", ".join(html.escape(p.display_name) for p in providers)
        # str.replace, not str.format: the template's CSS braces are literal.
        return (_TOKEN_MODE_HTML
                .replace("{provider_names}", names)
                .replace("{note}",
                         "Use the provisioned credential in the "
                         "<code>Authorization: Bearer</code> header. "
                         "Browser sign-in is unavailable for this deployment."))
    buttons = [
        _render_password_form(p, next_path, prefix=prefix)
        if getattr(p, "supports_password", False) else
        f'      <a class="provider-btn" '
        f'href="{prefix}/auth/login?provider={html.escape(p.name, quote=True)}{next_qs}">'
        f'Sign in with {html.escape(p.display_name)}</a>'
        for p in interactive
    ]
    needs_password_script = any(getattr(p, "supports_password", False) for p in interactive)
    html_out = _LOGIN_HTML_TEMPLATE.format(
        provider_buttons="\n".join(buttons),
        password_script=_PASSWORD_FORM_SCRIPT if needs_password_script else "",
    )
    # Inject the reverse-proxy prefix so the password-login JS can read
    # it from the <main> element's data attribute.  ``str.replace`` after ``str.format``
    # avoids interfering with the CSS ``{{ }}`` doubling in the template.
    return _apply_proxy_prefix(html_out, prefix)


def _apply_proxy_prefix(html_out: str, prefix: str) -> str:
    """Rewrite a rendered login-family page for a reverse-proxy sub-path.

    A no-op when *prefix* is empty (bare-root deploys are byte-for-byte
    unaffected): ``<main>`` gains ``data-prefix`` so the password-login JS (a
    plain string, never ``str.format``-aware) can prepend the prefix to its
    fetch target and post-login landing. Uses local system fonts with no external
    URLs to rewrite.
    """
    if not prefix:
        return html_out
    return html_out.replace("<main>", f'<main data-prefix="{prefix}">', 1)


def render_native_provider_choice_html(
        *, providers, authorize_path: str, code_challenge: str,
        code_challenge_method: str, redirect_uri: str, state: str,
        prefix: str = "") -> str:
    """Provider picker for a native authorize request with more than one interactive provider.

    Every link re-enters ``/auth/native/authorize`` with the SAME desktop PKCE inputs plus an
    explicit ``provider``, so the choice never leaves the validated native flow. ``prefix``
    (from ``X-Forwarded-Prefix``) marks the page so it works behind
    a reverse-proxy sub-path; the buttons' ``authorize_path`` is already prefixed by the caller.
    """
    common = {"code_challenge": code_challenge, "code_challenge_method": code_challenge_method,
              "redirect_uri": redirect_uri, "state": state}
    buttons = []
    for p in providers:
        href = html.escape(f"{authorize_path}?{urlencode({**common, 'provider': p.name})}",
                           quote=True)
        buttons.append(f'      <a class="provider-btn" href="{href}">'
                       f'Sign in with {html.escape(p.display_name)}</a>')
    if not buttons:
        return _EMPTY_HTML
    return _apply_proxy_prefix(
        _LOGIN_HTML_TEMPLATE.format(
            provider_buttons="\n".join(buttons), password_script=""),
        prefix)


def _render_password_form(provider, next_path: str, *, prefix: str = "") -> str:
    """Username/password form for a ``supports_password`` provider.

    ``next_path`` rides in a hidden field (already validated by the caller,
    HTML-escaped here). The provider name is a ``data-`` attribute so the
    script does not depend on field ordering.

    ``prefix`` — reverse-proxy path prefix (e.g. ``"/hermes"``); kept for
    interface parity with the other renderers (the submit handler reads
    the prefix from ``<main data-prefix>``).
    """
    pname = html.escape(provider.name, quote=True)
    plabel = html.escape(provider.display_name)
    safe_next = html.escape(next_path, quote=True) if next_path else ""
    return (
        f'      <form class="provider-form" data-provider="{pname}" '
        f'autocomplete="on">\n'
        f'        <div class="form-title">Sign in with {plabel}</div>\n'
        f'        <input type="hidden" name="next" value="{safe_next}">\n'
        f'        <label class="field">\n'
        f'          <span class="field-label">Username</span>\n'
        f'          <input class="field-input" type="text" name="username" '
        f'autocomplete="username" autocapitalize="none" '
        f'autocorrect="off" spellcheck="false" required>\n'
        f'        </label>\n'
        f'        <label class="field">\n'
        f'          <span class="field-label">Password</span>\n'
        f'          <input class="field-input" type="password" name="password" '
        f'autocomplete="current-password" required>\n'
        f'        </label>\n'
        f'        <div class="form-error" role="alert" hidden></div>\n'
        f'        <button class="provider-btn" type="submit">Sign in</button>\n'
        f'      </form>'
    )
