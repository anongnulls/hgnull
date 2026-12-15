# hgnull CLI Reference

Live sources when anything looks stale: `hgnull --help`, `hgnull <command> --help`.

### Global Flags

```
hgnull [flags] [command]        (no subcommand = interactive chat)

  --version, -V             Show version
  -z, --oneshot PROMPT      One-shot: print ONLY the final response (for scripts/pipes)
  -m MODEL  --provider P    Model/provider override for this invocation
  -t, --toolsets LIST       Comma-separated toolsets for this invocation
  --resume, -r SESSION      Resume session by ID or title
  --continue, -c [NAME]     Resume by name, or most recent session
  --worktree, -w            Isolated git worktree mode (parallel agents)
  --skills, -s SKILL        Preload skills (comma-separate or repeat)
  --profile, -p NAME        Use a named profile
  --yolo                    Skip dangerous command approval
  --tui / --cli             Force the Ink TUI / classic REPL
  --ignore-rules            Skip AGENTS.md/SOUL.md/memory/skill injection
  --safe-mode               Disable ALL customizations (troubleshooting)
  --pass-session-id         Include session ID in system prompt
```

### Chat

```
hgnull chat [flags]
  -q, --query TEXT          Single query, non-interactive
  --image PATH              Attach a local image to a single query
  -Q, --quiet               Suppress banner, spinner, tool previews
  --checkpoints             Enable filesystem checkpoints (/rollback)
  --max-turns N             Cap tool-calling iterations
  --source TAG              Session source tag (default: cli)
```
(plus the global flags above)

### Configuration

```
hgnull setup [section]      Wizard (model|tts|terminal|gateway|tools|agent)
hgnull model                Interactive model/provider picker
hgnull fallback [add|remove|list]  Fallback provider chain
hgnull config [show|edit|get|set|unset|path|env-path|check|migrate]
hgnull login / logout       OAuth sign-in / clear stored auth
hgnull doctor [--fix]       Check dependencies and config
hgnull status [--full]      Component summary (--full: every section)
```

### Tools & Skills

```
hgnull tools [list|enable NAME|disable NAME]   Per-platform toolsets (curses UI with no args)

hgnull skills list|browse|search QUERY|inspect ID
hgnull skills install ID    Hub identifier OR a direct https://…/SKILL.md URL
hgnull skills config        Enable/disable skills per platform
hgnull skills check|update|uninstall|publish PATH
hgnull skills tap add REPO  Add a GitHub repo as a skill source
hgnull bundles              Skill bundles (one /<name> alias loads several skills)
```

### MCP Servers

```
hgnull mcp add NAME (--url or --command) | remove | list | test NAME
hgnull mcp add NAME --url URL --auth oauth   Remote server with OAuth sign-in
hgnull mcp configure NAME             Toggle tool selection
hgnull mcp-serve                      Run hgnull as an MCP server (mcp-serve plugin)
```
Details (transport, tool discovery): `references/native-mcp.md`.

### Gateway (Messaging Platforms)

```
hgnull gateway run|install|start|stop|restart|status|setup
```

20+ platforms: Telegram, Discord, Slack, WhatsApp (Baileys + Business Cloud API), iMessage, Signal, Email, SMS, Matrix, Mattermost, Teams, LINE, SimpleX, ntfy, Google Chat, Home Assistant, DingTalk, Feishu, WeCom, Weixin, API Server, Webhooks. Open WebUI connects via the API Server adapter. Most adapters ship under `plugins/platforms/`.

### Sessions

```
hgnull sessions list|browse|rename ID TITLE|delete ID|export OUT|prune|stats
```

### Cron / Webhooks

```
hgnull cron list|create SCHED|edit ID|pause|resume|run ID|remove|status
    Schedules: '30m', 'every 2h', '0 9 * * *', ISO timestamp
hgnull webhook subscribe NAME|list|remove NAME|test NAME
```
Webhook payloads/routes: `references/webhooks.md`.

### Profiles

```
hgnull profile list|create NAME (--clone|--clone-all|--clone-from)|use|show|delete
hgnull profile rename A B | alias NAME | export NAME | import FILE
hgnull profile migrate-identity A B   Retry a completed rename's session/routing identity migration
```

### Credentials & Pools

```
hgnull auth                 Interactive credential manager
hgnull auth add [PROVIDER]  Add OAuth or API-key credential (openai-codex, …)
hgnull auth list|remove P IDX|reset PROVIDER|status
```
Multiple credentials per provider form a pool that rotates automatically and skips exhausted keys.

### Other

```
hgnull gui                  Native desktop app
hgnull dashboard            Web admin panel + embedded chat (--stop / --status)
hgnull proxy                OpenAI-compatible local proxy backed by an OAuth provider
hgnull kanban <verb>        Multi-agent work-queue board
hgnull project              Named multi-folder workspaces (see references/projects-and-folders.md)
hgnull skin list|use|set    Switch/tweak skins (see references/themes.md)
hgnull memory setup|status|off|reset   Memory provider
hgnull secrets bitwarden|onepassword   External secret stores
hgnull moa                  Mixture-of-Agents slots
hgnull hooks / security / backup / import / checkpoints / console
hgnull logs [-f] [errors]   View agent/error logs
hgnull send                 One-off message through a gateway platform
hgnull pairing / plugins / insights / journey / computer-use
hgnull acp                  ACP server (IDE integration)
hgnull completion bash|zsh|fish
hgnull update / uninstall
```

Plugin- and provider-supplied subcommands only appear once their plugin is installed/active.

### Where to Find Things

| Looking for... | Location |
|---|---|
| Config options | `hgnull config edit` |
| Tools / toolsets | `hgnull tools list` |
| Skills catalog | `hgnull skills list` |
| Provider setup | `hgnull model` |
| Env variables | `hgnull config env-path` |
| Gateway logs | `~/.hgnull/logs/gateway.log` (or `hgnull logs`) |
| Sessions | `hgnull sessions browse` (reads state.db) |
