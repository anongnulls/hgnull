# Web dashboard

Use the dashboard to manage profiles, edit configuration, configure credentials and monitor sessions. The browser UI uses React, TypeScript, Vite and Tailwind CSS.

## Development

Follow the [source installation instructions](../README.md) first. Run the following in a terminal from the repository root with port 9119 free. The subshell gives both processes the same fresh session credential and stops the backend when Vite exits.

```bash
(
  set +x
  HGNULL_DASHBOARD_SESSION_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(64))')" || exit 1
  export HGNULL_DASHBOARD_SESSION_TOKEN
  export HGNULL_DASHBOARD_URL=http://127.0.0.1:9119
  .venv/bin/hgnull dashboard --isolated --skip-build --no-open --port 9119 &
  backend=$!
  trap 'kill "$backend" 2>/dev/null || true' EXIT
  pnpm --dir web run dev
)
```

Open the one-use link Vite prints in the terminal within 60 seconds. It looks like `http://localhost:5173/__hgnull/dev-launch#ticket=…`. The page clears the ticket from the address bar, exchanges it for an HttpOnly cookie with `SameSite=Strict`, then opens the dashboard. The tab keeps a readiness marker in `sessionStorage` across reloads. If the link expires, restart Vite with `r` and Enter for a fresh link. Vite omits the link when output is piped.

Keep the development server local. The exchange checks the immediate connection, so a reverse proxy or tunnel on this machine could make a remote request appear local. Vite serves files from the workspace and refuses `file:` values for the session credential. Keep credentials out of the source tree.

Vite forwards API requests, socket upgrades and dashboard plugin assets to `HGNULL_DASHBOARD_URL`, which defaults to `http://127.0.0.1:9119`. If you change ports, update both the URL and the backend's `--port` option.

## Build and test

Run these commands from the repository root.

```bash
pnpm build:web
pnpm --dir web run test
```

The backend serves the compiled dashboard. Rebuild and restart `hgnull dashboard` to see changes there, or use the Vite link during development for live reload.

## Source layout

| Path | Purpose |
| --- | --- |
| `src/main.tsx`, `src/App.tsx` | Browser entry point, routing and layout |
| `src/components/ui/` | Shared controls and typography |
| `src/lib/api.ts` | Typed requests and socket URLs |
| `src/lib/launch-session.ts` | Tab readiness after sign-in |
| `src/pages/` | Session browser, configuration editor and other views |
| `src/themes/`, `src/index.css` | Theme presets, context and shared styles |

## Typography and contrast

Use shared components for controls and layout. Let each component inherit the selected theme's local font stack. Reserve monospace for code, commands and literal values such as environment keys. Keep labels in sentence case and preserve the original case of user content.

Use `text-xs` (12px) or larger for labels, hints, counts and body copy. Smaller sizes suit purely decorative elements. Keep text opacity at or above 0.7 and avoid applying extra opacity to a color token that already carries alpha.

| Text token | Typical use |
| --- | --- |
| `text-text-primary` | Body text |
| `text-text-secondary` | Subtitles, metadata and inactive navigation |
| `text-text-tertiary` | Captions and footnotes |
| `text-text-disabled` | Unavailable controls |
| `text-text-on-accent` | Labels on filled actions |

Use theme tokens for backgrounds and states. Pair status indicators with visible text or a recognizable shape. Check contrast and keyboard focus in light, dark and alternate themes.
