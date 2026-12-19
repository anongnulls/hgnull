# hgnull

> **Independent Community Fork:** `hgnull` is an independent, [MIT-licensed](LICENSE) community fork of [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent). It is **not** affiliated with, endorsed by, or sponsored by Nous Research.
>
> **100% Source-Only / Zero Prebuilt Binaries / No Official npm, PyPI, crates.io, or Homebrew Packages:** The ONLY canonical source for `hgnull` is `https://github.com/heuraxiom/hgnull`. Do not install prebuilt installers, DMGs, binaries, or third-party registry packages claiming to be `hgnull`. Always clone directly from Git and verify signed release tags with `git verify-tag` (never trust unsigned `/archive/*.tar.gz` tarballs). Maintainer SSH signing key fingerprint: `SHA256:yJPC2aYXhYq53vJzoT/TAvcXEIQxAEfV1hEb5jPm0Fs`.

Before building, [verify the baseline tag and current commit](SECURITY.md#verify-a-fresh-clone).

A local-first Python AI agent with a CLI, an Ink terminal UI, a React browser workspace, and a native macOS WKWebView app.

The supported build targets are macOS and Linux. The optional Android
packaging scripts require a separately prepared Termux payload. This
checkout omits Android runtime archives and cannot produce that payload
from the desktop lockfile. The builder lookup falls back to a pinned
container on a cache miss. Publishing a derived builder requires an
explicit `--push` and an authenticated Docker client.

## Quick start (build from source)

Already have a clone? [Check the remote address](docs/INSTALL.md#existing-clones) before updating or migrating.

Required toolchain on macOS and Linux:
- Git, Bash, `just` 1.59.0, Python 3.14.11, `uv` 0.13.15, Node.js 26.15.0, and `pnpm` 12.29.0
- **macOS (14+):** Xcode Command Line Tools and `sandbox-exec`
- **Linux (`just check`):** GCC, `iproute2`, `util-linux`, `strace`, and unprivileged user/network namespaces

```sh
git clone https://github.com/heuraxiom/hgnull.git
cd hgnull
just install
just build
just check
export PATH="$PWD/.venv/bin:$PATH"
hgnull --version
if [ "$(uname -s)" = Darwin ]; then open dist/hgnull.app; fi
```

`just install` resolves locked Python and Node dependencies (requiring network access to package registries) and compiles the web UI, TUI, and macOS `.app` (`dist/hgnull.app`). Use `just build` for incremental rebuilds and `just check` to run static privacy checks and sandboxed egress tests.

To symlink `hgnull` and `hgnull-acp` into your `PATH`, set `HGNULL_BIN_DIR` before `just install`. To copy the macOS bundle, set `HGNULL_APP_INSTALL_DIR` to an unused destination. Keep the repository checkout and `.venv` in place because both the symlinks and the app helper execute `.venv/bin/python`.

See [docs/INSTALL.md](docs/INSTALL.md) for full build, uninstall, and troubleshooting details, and [docs/SSH.md](docs/SSH.md) for remote SSH workflows.

## Usage

- `hgnull --cli` starts the classic Python REPL, `hgnull --tui` starts the interactive Node/Ink terminal UI, and `hgnull model` selects a model provider.
- `hgnull webapp` starts the local browser workspace (updating the profile's web settings and starting or restarting the gateway if needed). Keep printed one-use launch links private. Check status with `hgnull webapp --status`. The older `dashboard` subcommand is deprecated.
- `hgnull desktop` opens `dist/hgnull.app` on macOS (or `"$HGNULL_APP_INSTALL_DIR/hgnull.app"` when configured).
- For editor integration via Agent Client Protocol, install the optional extra with `uv sync --locked --no-dev --extra acp` and invoke `.venv/bin/hgnull-acp`.
- This fork replaces the upstream Electron wrapper with a native macOS Cocoa/WKWebView shell (`macos/main.m`), removes hosted relays and remote plugin/model catalogs, and vendors local browser automation in [packages/browser-harness-gnull/](packages/browser-harness-gnull/).

### Plugin changes for linked profiles

The CLI can launch a named profile whose owner linked it to an external directory. Dashboard and Desktop can apply plugin changes to open chats only when the named profile resolves directly under the installation's `profiles/` directory. This includes links to live sibling profiles.

After a CLI install, enable or update, check the backend message even if the gateway reloaded successfully. If live activation failed, restart the backend serving that profile or quit and reopen Desktop to pick up saved changes. Restarting a shared dashboard does not grant it access to an external profile. Use the CLI for that profile or keep its home directly under `profiles/` for live dashboard activation.

### Provider setup

The [static provider catalog](hermes_cli/models_catalog_static.py) lists supported providers including Claude Code, ChatGPT/Codex, Grok, and MiniMax. Confirm your account eligibility and billing route before running tasks.

- **Claude subscription:** Sign in with `hgnull auth add claude-code` (check status with `hgnull auth status claude-code` or sign out with `hgnull auth logout claude-code`), then select Claude Code in `hgnull model` or run `.venv/bin/hgnull --provider claude-code --model sonnet`. Set `HGNULL_CLAUDE_CODE_PATH` to target a specific binary. The separate Anthropic API provider bills per API token.
- **Google AI Ultra:** Provide your own Google-approved OAuth desktop client via `HGNULL_GOOGLE_OAUTH_CLIENT_ID` and `HGNULL_GOOGLE_OAUTH_CLIENT_SECRET`, then run `hgnull auth add google-ai-ultra` and pick it in `hgnull model`. No shared client credentials are bundled.
- **Optional custom portal:** Configuring [hermes_cli/auth_nous.py](hermes_cli/auth_nous.py) requires explicit `NOUS_PORTAL_BASE_URL`, `NOUS_INFERENCE_BASE_URL`, and `HGNULL_PORTAL_CLIENT_ID` values.

Tavily search and page extraction require `TAVILY_API_KEY`. Anonymous vendor search and extraction through the upstream free pool are disabled. A legacy `web.provider_tier.tavily: free` setting blocks Tavily even with a saved key. Choose keyed access only if you intend to use your provider account and its quota.

The managed web gateway is disabled. A saved `web.backend: nous` or `web.use_gateway: true` blocks direct requests even with saved keys. An explicit `web.search_backend` or `web.extract_backend` overrides that choice only for its own capability. A lone `nous` capability pin also prevents paid autodetection for an unconfigured sibling.

### Testing a private model server in the dashboard

Save the model name and base URL in the selected profile before testing a local server. A private IP address or `localhost` resolving to loopback needs only that save. For a hostname that resolves to a private address, also add the exact base URL to the `dashboard` section of the same profile's `config.yaml`. The list starts empty.

```yaml
dashboard:
  private_model_endpoints:
    - https://models.example.org:8443/v1
```

Only add names whose DNS and service you trust. Validation can send the API key you enter to the resolved address. The scheme, hostname, port and path must match the saved endpoint. The dashboard checks each connection during model discovery and the subsequent transport test.

If discovery tries a private URL with `/v1` added or removed, that alternate base needs its own save and, for a hostname, its own list entry. To approve only one path, enter the exact base that serves your models. Remove the URL from the list to revoke private access. Link-local and metadata addresses remain blocked.

### Windows dashboard media

Use a local drive path or a local file URL for Windows dashboard media. If the dashboard has a locked files root, keep the file inside it. The dashboard rejects UNC paths before lookup, including loopback shares, because a share can redirect a lookup to another host.

### Resuming work after a credential upgrade

**Upgrade all processes sharing a profile together.** Stop the gateway, CLI sessions and background workers before upgrading. Keep an encrypted, consistent backup of the complete profile, including the session store and credential sidecars. Older versions cannot verify new launch-key receipts or reliably recognize spent refresh tokens. Never mix versions on a shared store or open an upgraded profile with an older build.

To roll back, stop every writer first. Restore a complete pre-upgrade backup into a separate profile or start with an empty profile if no backup exists. A restored refresh token may already be spent. Revoke affected grants at the provider and sign in again before resuming work. Keep the upgraded profile isolated.

If a session reports an older credential binding, check the provider in the same profile and start a fresh session with `/new`. The previous transcript remains available. Start a new delegation for any task that reports an older endpoint binding.

For a revoked or spent grant, run `hgnull auth add <provider>` and complete the sign-in prompt. Use `hgnull auth add claude-code` for a Claude subscription. An older spent-rotation record blocks the affected credential source. Leave that record in place to prevent replay. Independent grants remain usable. A borrowed credential keeps its existing cooldown when its fingerprint is upgraded.

## Profiles, egress controls, and reporting

State lives under `~/.hgnull` by default and can be isolated per process with `HGNULL_HOME`. Spawned external harnesses (Claude Code, Codex app-server, ACP clients) run inside `<HGNULL_HOME>/providers/<driver>/` and local stdio MCP servers run inside `<HGNULL_HOME>/mcp/<server-id>/` with bare allowlisted environments, while ambient host environment variables, working-directory `.env` files, cloud SDK credential chains (`~/.aws`, `~/.config/gcloud`, `~/.azure`), and host browser profile auto-discovery are disabled by default (set `HGNULL_ALLOW_AMBIENT_AUTH=1` to opt in to host auth fallback, or `BU_CDP_WS`/`BU_CDP_URL` for explicit CDP browser endpoints). Sending prompts, running tools, or enabling messaging gateways transmits data to whichever providers, external CLIs, or endpoints you configure. See [PRIVACY_AUDIT.md](PRIVACY_AUDIT.md) for details on what the egress guards and automated checks cover, and [SECURITY.md](SECURITY.md) for private security and privacy reporting.

## Attribution and license

`hgnull` is an independent [MIT-licensed](LICENSE) fork of [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent), based on scrubbed baseline `hgnull-baseline` (`7847a8e6cc455bc38641aa83813faa360976690b`; see [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt)).

[Agent guide](AGENTS.md) · [Architecture](ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md) · [Notice](NOTICE) · [Third-party licenses](THIRD_PARTY_LICENSES.txt)
