# hgnull

## Build, install, and verify

Toolchain: Git, Bash, `just` 1.59.0, Python 3.14.11, `uv` 0.13.15, Node.js 26.15.0, `pnpm` 12.29.0.
macOS 14+ additionally requires Xcode Command Line Tools and `sandbox-exec`.
Linux checks require GCC, `iproute2`, `util-linux`, `strace`, and unprivileged user/network namespaces.

```sh
git clone https://github.com/tenignull/hgnull.git
cd hgnull
just install
just build
just check
export PATH="$PWD/.venv/bin:$PATH"
hgnull --version
if [ "$(uname -s)" = Darwin ]; then open dist/hgnull.app; fi
```

- On macOS, `just build` writes `dist/hgnull.app`. Keep this checkout and `.venv/` in place because linked binaries and the `.app` helper invoke `.venv/bin/python`.
- Launch the terminal UI with `hgnull --tui`, the Python REPL with `hgnull --cli`, or the browser workspace with `hgnull webapp`.
- Set `HGNULL_BIN_DIR` before `just install` to symlink `hgnull` and `hgnull-acp`, or `HGNULL_APP_INSTALL_DIR` on macOS to copy `dist/hgnull.app` to an unused destination.
- Additional build and SSH details live in [docs/INSTALL.md](docs/INSTALL.md) and [docs/SSH.md](docs/SSH.md).

## Key environment variables

- `HGNULL_HOME` — profile directory override (default `~/.hgnull`); always use a temporary directory for tests so user state is untouched.
- `HGNULL_ALLOW_AMBIENT_AUTH=1` — opt in to host shell API keys, working-directory `.env` fallback, and ambient cloud SDK credential chains (`~/.aws`, `~/.config/gcloud`, `~/.azure`); off by default.
- `HGNULL_STRICT_EGRESS=1` — restrict covered outbound network calls to loopback and allowlisted hosts ([PRIVACY_AUDIT.md](PRIVACY_AUDIT.md)).
- `HGNULL_ALLOWED_EGRESS_HOSTS` — comma-separated hostnames or suffixes allowed in strict mode.
- `ERR_HGNULL_EGRESS_BLOCKED` — error code emitted when a covered egress request is denied.
- `just check` runs `build`, `audit-privacy`, and `test-egress` (with `HGNULL_REQUIRE_OS_SANDBOX=1`).

## Repository conventions

- Keep profile state isolated under `HGNULL_HOME` and avoid touching unrelated application directories or host credentials during development.
- Preserve built-in theme switching alongside the default monochrome light/dark palettes across the web dashboard, TUI, and macOS shell.
- Keep credentials, session logs, and diagnostic captures out of commits and issue reports; see [SECURITY.md](SECURITY.md).
