# Architecture overview

`hgnull` is organized around a Python agent core paired with four local user interfaces: a Python CLI, a Node/Ink terminal UI, a React browser workspace, and a native macOS WKWebView shell.

## Interfaces and entry points

| Command | Implementation | Runtime architecture |
| :--- | :--- | :--- |
| `hgnull --cli` | [hermes_cli/main.py](hermes_cli/main.py) | Direct in-process Python CLI and REPL. |
| `hgnull --tui` | [hermes_cli/main_tui_launch.py](hermes_cli/main_tui_launch.py), [ui-tui/src/entry.tsx](ui-tui/src/entry.tsx) | Node/Ink terminal frontend communicating over stdio with the Python gateway ([tui_gateway/entry.py](tui_gateway/entry.py)). |
| `hgnull webapp` | [hermes_cli/webapp_launcher.py](hermes_cli/webapp_launcher.py), [web/](web/) | Local FastAPI server serving the compiled React UI (`hermes_cli/web_dist/`) on `127.0.0.1` with one-use launch links exchanged for `HttpOnly; SameSite=Strict` cookies. |
| `open dist/hgnull.app` | [macos/main.m](macos/main.m) | Native macOS Cocoa/WKWebView app wrapping the local web workspace with loopback-only `WKContentRuleList` and navigation guards. |
| `hgnull-acp` | [acp_adapter/entry.py](acp_adapter/entry.py) | JSON-RPC Agent Client Protocol server over stdio for editor integrations (requires the optional `acp` extra). |

### macOS app lifecycle

On launch, `hgnull.app` checks for a running local server and requests a one-use window ticket. If none is running, it spawns the Python backend and waits on an anonymous readiness pipe before loading the WKWebView once content rules are active. Closing the window (`Cmd+W`) keeps the process alive for fast reopening from the Dock; quitting (`Cmd+Q`) stops any backend process started by that app instance while leaving independently started gateways running.

## Turn execution flow

1. **Profile and session lookup:** [hermes_constants.py](hermes_constants.py) resolves `HGNULL_HOME` (default `~/.hgnull`) and optional named profiles under `profiles/<name>`.
2. **Prompt assembly and model call:** [run_agent.py](run_agent.py) combines session history, instructions, memories, and tool schemas and dispatches the request through [hermes_cli/auth.py](hermes_cli/auth.py) and [agent/transports/](agent/transports/).
3. **Tool execution:** Model tool calls route through [tools/registry.py](tools/registry.py) (filesystem, terminal, local document extraction via [tools/read_extract.py](tools/read_extract.py), MCP servers, and local CDP browser automation via [packages/browser-harness-gnull/](packages/browser-harness-gnull/)).
4. **Persistence and background adapters:** Conversations and project metadata persist in SQLite under `HGNULL_HOME`. Optional [messaging gateways](gateway/run.py) and [cron jobs](cron/) can run outside interactive sessions.

## Isolation and security controls

- **Profile and harness isolation:** [agent/isolation.py](agent/isolation.py) confines external harnesses (Claude Code, Codex app-server, ACP clients) under `<HGNULL_HOME>/providers/<driver>/` and local stdio MCP servers under `<HGNULL_HOME>/mcp/<server-id>/` with bare allowlisted environments. Ambient host environment variables, cwd `.env` files, and cloud SDK default chains (`~/.aws`, `~/.config/gcloud`, `~/.azure`) are ignored unless `HGNULL_ALLOW_AMBIENT_AUTH=1`; automatic external CLI login import is disabled ([agent/credential_sources.py](agent/credential_sources.py)), host browser auto-discovery requires an explicit CDP URL or `BU_ALLOW_HOST_BROWSER_DISCOVERY=1`, and `skills.external_dirs` is mounted read-only by [tools/skill_manager_tool.py](tools/skill_manager_tool.py).
- **Network guards:** [hgnull_hardening.py](hgnull_hardening.py) installs Python audit hooks and SDK header scrubbers before third-party modules load; [ui-tui/src/lib/egressFirewall.ts](ui-tui/src/lib/egressFirewall.ts) enforces equivalent host rules in the Node TUI process; [hermes_cli/webapp_page_policy.py](hermes_cli/webapp_page_policy.py) restricts web dashboard origins and CSP.
- **Build pipeline:** [Justfile](Justfile) orchestrates locked dependency installs (`uv.lock`, `pnpm-lock.yaml`), frontend builds (`pnpm build`), native macOS packaging ([scripts/build-macos-app.mjs](scripts/build-macos-app.mjs)), static audits ([scripts/audit-privacy.py](scripts/audit-privacy.py)), and sandboxed egress tests ([scripts/test-egress.py](scripts/test-egress.py)).
