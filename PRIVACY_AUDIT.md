# Privacy and network behavior in `hgnull`

This document summarizes what network traffic `hgnull` can generate, how its built-in egress filters work, and what the automated checks verify.

## Outbound network paths

Installing dependencies and building (`just install`) fetches locked Python and JavaScript packages from upstream registries via `uv` and `pnpm`. That build-time traffic is separate from application runtime behavior.

The following runtime paths can make network requests. Integrations can continue operating in the background.

| Action or feature | Component | Data sent and scope |
| :--- | :--- | :--- |
| Opening the web workspace or macOS `.app` | Browser or WKWebView -> local FastAPI server (`127.0.0.1`) | Loopback-only workspace state, session history, and ephemeral per-boot auth cookies. An independently started gateway can stay running after closing a window. |
| Signing in or selecting a model provider | [hermes_cli/auth.py](hermes_cli/auth.py) or external provider CLI | Account credentials, OAuth authorization/refresh tokens, and plan metadata sent to the chosen identity provider. |
| Enabling the optional custom portal | [hermes_cli/auth_nous.py](hermes_cli/auth_nous.py) | Device client ID and auth tokens go to `NOUS_PORTAL_BASE_URL`; prompts go to `NOUS_INFERENCE_BASE_URL`. Both URLs must be configured explicitly. |
| Sending prompts or resuming a session | [run_agent.py](run_agent.py) and active transport | Conversation history, system instructions, memories, attachments, tool schemas, and tool outputs sent to the selected model endpoint. |
| Invoking tools, skills, MCP servers, or browser automation | Tool registry and [packages/browser-harness-gnull/](packages/browser-harness-gnull/) | Tool inputs, HTTP requests, MCP server traffic, and any pages or subresources loaded by the automated browser. |
| Running messaging gateways or scheduled jobs | [gateway/](gateway/) and [cron/](cron/) | Inbound/outbound chat messages, attachments, and scheduled task payloads transmitted even without an interactive UI open. |

Local CLI and TUI sessions show up to eight HTTP response hosts per dispatched tool from instrumented HTTPX, requests and aiohttp calls. The display omits URL paths, queries and credentials. Opaque subprocesses, external browsers, other transports and activity outside the tool context remain unknown. A response can also come from a proxy or a mock. This is not a packet trace. A blocked request alone never counts as a response.

External first-party CLIs (such as Claude Code or Codex) manage their own sign-in, metering, and telemetry according to their provider policies.

Tavily sends search queries or extraction URLs and a bearer key to `api.tavily.com` or your configured `TAVILY_BASE_URL`. Only use an override you trust with the key. Selecting Tavily without a key leaves it unavailable. The upstream anonymous search and extraction pool is disabled. A legacy free-only choice under `web.provider_tier` blocks keyed calls to that vendor, including Tavily, Exa, Parallel, Perplexity, Brave and Firecrawl.

The managed web gateway is disabled. A saved `web.backend: nous` or `web.use_gateway: true` blocks direct requests even with saved keys. An explicit `web.search_backend` or `web.extract_backend` overrides that choice only for its own capability. A lone `nous` capability pin also prevents paid autodetection for an unconfigured sibling.

Web search caches and in-flight requests are partitioned by profile. If an active credential scope lacks a matching profile home, search and extraction skip cache reuse. Firecrawl requires a profile API key for the cloud service or an explicit `FIRECRAWL_API_URL` for a self-hosted instance. Anonymous cloud search and the old managed web gateway are disabled.

Direct web providers read API keys and endpoint overrides from the active profile. Shell overrides require `HGNULL_ALLOW_AMBIENT_AUTH=1`. Keenable remains disabled, including when a legacy profile has its key. The optional DuckDuckGo worker gets an isolated home and only the bundled Python module path. Strict mode blocks the worker because it uses native networking.

## Harness, MCP, and ambient credential isolation

[agent/isolation.py](agent/isolation.py) and [hermes_constants.py](hermes_constants.py) isolate spawned provider harnesses, local stdio MCP servers, and credential resolution inside `HGNULL_HOME`:

- **Isolated provider homes & macOS file keychain:** External harnesses (Claude Code, Codex app-server, and generic ACP clients) are spawned with `0700` synthetic `HOME`/`USERPROFILE` and `XDG_*` trees under `<HGNULL_HOME>/providers/<driver>/` and a bare allowlisted environment (`PATH`, locale, `TERM`, TLS certs, `TMPDIR`, `HGNULL_HOME`, plus macOS `USER`/`LOGNAME` for Claude Code). On macOS, [agent/isolated_macos_keychain.py](agent/isolated_macos_keychain.py) provisions and unlocks an isolated `0600` file keychain (`<synthetic HOME>/Library/Keychains/isolated.keychain-db`), companion `0600` `.keychain-pass`, and `0600` `<synthetic HOME>/Library/Preferences/com.apple.security.plist` inside `0700` `Library` directories so fork-managed Claude Code sign-in (`hgnull auth add claude-code`) and turns never touch the host Login Keychain. Host toolchain pointers (`CARGO_HOME`, `RUSTUP_HOME`, `GOPATH`, `GIT_CONFIG_GLOBAL`, `SSH_AUTH_SOCK`) and host provider/cloud variables are excluded by default. With `HGNULL_ALLOW_AMBIENT_AUTH=1`, Claude Code can inherit `CLAUDE_CODE_OAUTH_TOKEN`, and Codex can inherit `CODEX_API_KEY` or, as fallback, `OPENAI_API_KEY`. Stdio MCP servers do not receive those ambient grants.
- **Isolated stdio MCP servers:** Local stdio MCP servers launched via [tools/mcp/transport.py](tools/mcp/transport.py) run under `<HGNULL_HOME>/mcp/<server-id>/{home,xdg}` with `npm_config_cache` pinned to `<HGNULL_HOME>/cache/mcp-npx` and only explicitly configured `env` entries passed through.
- **Ambient host auth disabled by default:** [agent/secret_scope.py](agent/secret_scope.py), [agent/credential_pool.py](agent/credential_pool.py), [hermes_cli/env_loader.py](hermes_cli/env_loader.py), and the AWS Bedrock, Google Vertex, and Azure Entra ID adapters ignore ambient host environment variables, working-directory `.env` files, and host cloud stores (`~/.aws`, `~/.config/gcloud`, `~/.azure`) unless `HGNULL_ALLOW_AMBIENT_AUTH=1` is explicitly set. Credentials stored inside `$HGNULL_HOME/.env`, `$HGNULL_HOME/auth.json`, and `$HGNULL_HOME/credentials/` continue to work without ambient opt-in.
- **Browser discovery:** [packages/browser-harness-gnull/](packages/browser-harness-gnull/) requires an explicit `BU_CDP_WS`/`BU_CDP_URL` endpoint and does not auto-scan host Chromium/Chrome/Arc/Brave/Edge profile directories for `DevToolsActivePort` unless `BU_ALLOW_HOST_BROWSER_DISCOVERY=1` is set.
- **Browser actions** — `browser_exec` uses the execution approval policy and accepts only browser helper calls with literal arguments. The helper does not execute submitted Python, raw CDP, arbitrary JavaScript or workspace extensions. It checks explicit navigation URLs and the active tab before reading or interacting with it and before returning results. The browser controls redirects, page scripts, downloads and subresource requests. These checks can block further actions on a redirected page but cannot prevent the browser from making the initial request to that page. Use browser or network isolation when every request must be restricted.
- **User terminal tool:** Interactive shell commands in [terminal_backends/local.py](terminal_backends/local.py) retain the user's host `HOME` for repository workflows while filtering known credentials and names such as `*_TOKEN`, `*_SECRET` and `*_PASSWORD`. Explicit passthrough can supply operator credentials. These filters cannot protect files in the home directory, commands in shell startup files or arbitrary variables with unrecognized names.

## Runtime egress filters

The Python and Node clients suppress stock HTTP user agents and optional SDK attribution headers. MCP initialization requires a client name and version. The probe and the session both send `client` and `1`. OAuth registration uses `hgnull` for consent unless you configure a client name. Explicit custom user agents, authentication and protocol headers can still identify a caller.

A fresh profile has no trial model. The dashboard shortens internal CLI logger prefixes for readability. Turn on **Raw** in Logs to see the original entries. The underlying log files are unchanged.

Both the Python runtime ([hgnull_hardening.py](hgnull_hardening.py)) and the Node/Ink TUI ([ui-tui/src/lib/egressFirewall.ts](ui-tui/src/lib/egressFirewall.ts)) enforce destination checks on standard networking APIs:

- Cloud instance metadata endpoints (`169.254.169.254`, `metadata.google.internal`, etc.) and telemetry/catalog domains listed in [strip-manifest.json](strip-manifest.json) are blocked unconditionally.
- Setting `HGNULL_STRICT_EGRESS=1` additionally blocks all non-loopback requests except hostnames or suffixes listed in `HGNULL_ALLOWED_EGRESS_HOSTS` (or dynamically registered in Python).
- Denied requests raise `ERR_HGNULL_EGRESS_BLOCKED`.
- The web dashboard applies its own Content-Security-Policy and origin checks in [hermes_cli/webapp_page_policy.py](hermes_cli/webapp_page_policy.py).

**Scope limits:** Application-level hooks cover Python and Node networking APIs inside `hgnull`, not arbitrary subprocesses, native extensions, or external browsers. For example, when you choose the [Claude Code provider](plugins/model-providers/claude-code/), `hgnull` spawns the local `claude` executable and strict mode blocks spawning that external process. When strong isolation is needed, run inside an OS sandbox, container, or dedicated VM.

The [local Google provider](plugins/model-providers/google/) adapts the MIT plugin at commit `006253fa6fd766b05461b44b28aa613111be701b` from `NousResearch/hermes-official-plugins`. It ships without shared OAuth client credentials; users who want Google AI Ultra supply their own desktop OAuth client via `HGNULL_GOOGLE_OAUTH_CLIENT_ID` and `HGNULL_GOOGLE_OAUTH_CLIENT_SECRET`.

## Removed upstream surfaces

Compared to the pinned upstream commit (`7847a8e6cc455bc38641aa83813faa360976690b`), `hgnull` removes the Electron desktop tree, hosted relay services, telemetry exporters, auto-updaters, and remote plugin/model catalogs. See [strip-manifest.json](strip-manifest.json) for the full list of removed paths, banned packages, and blocked domains, and [fork-stubs-manifest.json](fork-stubs-manifest.json) for fork-maintained modules and compatibility stubs (such as [agent/relay_runtime.py](agent/relay_runtime.py)). Because this repository uses a scrubbed baseline (`hgnull-baseline`) without raw upstream commit objects, inspect the fork's commit history with `git log --stat hgnull-baseline..HEAD` or compare against an independent checkout of the pinned upstream commit.

## Automated verification

After building with `just install`, run the static and sandboxed runtime checks from the repository root using a disposable `HGNULL_HOME`:

```sh
HGNULL_HOME=$(mktemp -d) just audit-privacy
HGNULL_HOME=$(mktemp -d) just test-egress
```

- **`just audit-privacy`** ([scripts/audit-privacy.py](scripts/audit-privacy.py)) validates manifests, lockfiles (`uv.lock`, `pnpm-lock.yaml`), banned dependencies, banned domains in source and compiled frontend bundles, Unicode bidi/tag characters, and monochrome theme tokens.
- **`just test-egress`** ([scripts/test-egress.py](scripts/test-egress.py)) runs with `HGNULL_REQUIRE_OS_SANDBOX=1` (`sandbox-exec` on macOS, `unshare -Urnm` + `strace`/`LD_PRELOAD` on Linux) to exercise in-process egress blocks, cold CLI commands, a loopback mock model turn, SDK header scrubbing, browser-harness offline settings, profile isolation, web server request checks, and sentinel-leak tests for provider homes, stdio MCPs, ambient auth gating, and host browser auto-discovery.

For an optional local dashboard smoke test, set `HGNULL_PLAYWRIGHT_CORE` to an existing Playwright Core package directory and `HGNULL_CHROMIUM` to its Chromium executable. Run `node scripts/test-dashboard.mjs` after building. It uses a disposable profile, checks 13 routes in light and dark modes, and switches themes across reloads. It checks page HTTP requests, without measuring browser process traffic.

Because `test-egress.py` exercises synthetic local fixtures rather than live third-party accounts, manually verifying live provider sign-in, interactive TUI/macOS window sessions, and real browser workflows under an external packet or syscall monitor is recommended whenever auditing a specific deployment.

If you observe unexpected network activity, report it privately following [SECURITY.md](SECURITY.md).
