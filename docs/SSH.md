# Using `hgnull` over SSH

You can run `hgnull` on a remote Linux or macOS machine over OpenSSH in three ways:

1. **Gateway SSH connections** (`hermes_cli/gateway_connections_ssh.py`, `hermes_cli/gateway_connections_ssh_remote.py`), which start or reuse an isolated `hgnull serve` process over an OpenSSH `ControlMaster` and forward a local `127.0.0.1` port to it.
2. **Remote browser workspace (`hgnull webapp`)** forwarded to your local browser with `ssh -L`.
3. **Interactive terminal UI (`hgnull --tui`)** run directly inside an interactive SSH session.

## Source installation on the remote machine

`hgnull` is built from source rather than downloaded as prebuilt binaries. Neither the CLI nor the SSH gateway connector copies installers or external binaries onto remote hosts, so install from a checkout on the remote machine first:

- **Toolchain:** Git, Bash, `just` 1.59.0, Python 3.14.11, `uv` 0.13.15, Node.js 26.15.0, `pnpm` 12.29.0, and system `python3` available on the non-interactive SSH `$PATH`.
- **Optional check dependencies:** GCC, `iproute2`, `util-linux`, `strace`, and unprivileged user/network namespaces on Linux; macOS 14+, Xcode Command Line Tools, and `sandbox-exec` on macOS.
- **Authentication:** Key-based OpenSSH access (via `ssh-agent` or `~/.ssh/config`) so `BatchMode=yes` succeeds without interactive prompts.

On the remote host:

```sh
git clone https://github.com/heuraxiom/hgnull.git
cd hgnull
HGNULL_BIN_DIR="$HOME/.local/bin" just install
```

Keep the cloned repository and its `.venv` directory in place because the symlinks in `$HGNULL_BIN_DIR` point into `.venv/bin/`. Optionally run `just check` on the remote host to verify the local build and runtime guards.

## Verifying remote SSH access

From your local machine, confirm that key-based SSH works non-interactively and that `python3` and `hgnull` are reachable on the remote host (`<host>`):

```sh
ssh -o BatchMode=yes <host> 'PATH="$HOME/.local/bin:$PATH"; command -v python3 && command -v hgnull && hgnull --version && hgnull serve --help | grep -q -- --ssh-session-token-file'
```

A zero exit status confirms that both binaries are found and that `hgnull serve` supports SSH session token ownership.

## Connection options

### 1. Gateway SSH connector

Configure the remote host in your saved gateway connections with:

- Host, SSH user, port (default `22`), and optional identity file (or rely on `~/.ssh/config` and `ssh-agent`).
- **Remote executable path:** set explicitly to `~/.local/bin/hgnull` (or `<checkout>/.venv/bin/hgnull`). Leaving this field blank skips `~/.local/bin/hgnull` and falls back to legacy discovery paths.
- Optional remote profile name (`--profile <name>`).

When connecting, the connector checks that no remote update lock is active, writes an ephemeral per-session token under `~/.hgnull/desktop-ssh/<ownership-id>/<nonce>.token` (mode `0600`), starts `hgnull serve --isolated --host 127.0.0.1 --port 0 --ssh-session-token-file ... --ssh-owner-nonce ...`, and forwards a local loopback port over the `ControlMaster`.

### 2. Remote browser workspace over `ssh -L`

`hgnull webapp` binds to `127.0.0.1:9120` by default. Forwarding that loopback port over SSH keeps the dashboard off the network while preserving browser secure-context APIs (clipboard, microphone, notifications) on `127.0.0.1`:

1. On the remote host, start the web server without opening a remote browser:
   ```sh
   hgnull webapp --no-open
   ```
   This prints a one-use loopback sign-in link on `http://127.0.0.1:9120/...` (pass `--port <port>` to choose another port).
2. On your local machine, forward the port:
   ```sh
   ssh -N -L 9120:127.0.0.1:9120 <host>
   ```
   If port `9120` is busy locally, bind a different local port (such as `-L 19120:127.0.0.1:9120`) and adjust the port in the printed link accordingly.
3. Open the one-use link in your local browser and keep it private.
4. Check status with `hgnull webapp --status` or revoke active sessions with `hgnull webapp --sign-out`.

### 3. Interactive terminal UI over SSH

```sh
ssh -t <host> 'PATH="$HOME/.local/bin:$PATH" hgnull --tui'
```

In terminals that support DEC private mode 2031 (`CSI ? 2031 h` / `CSI ? 996 n`), `hgnull --tui` tracks light/dark appearance changes over SSH and restores terminal colors via OSC 111/110/112 on exit.

## Remote profiles and egress settings

- **Profiles:** Set `HGNULL_HOME` on the remote host (default `~/.hgnull`) or pass `--profile <name>`. The gateway SSH connector stores remote ownership metadata and logs under `~/.hgnull/desktop-ssh/` (mode `0700`).
- **Strict egress:** Set `HGNULL_STRICT_EGRESS=1` and `HGNULL_ALLOWED_EGRESS_HOSTS` on the remote host to restrict covered outbound requests; blocked requests return `ERR_HGNULL_EGRESS_BLOCKED`.

## Troubleshooting

- **`hgnull is not installed on the remote host`:** Set the remote executable path explicitly to `~/.local/bin/hgnull` (or `<checkout>/.venv/bin/hgnull`) and verify it is executable (`ls -l ~/.local/bin/hgnull`).
- **Authentication or host-key failure:** The connector uses `BatchMode=yes` and `StrictHostKeyChecking=accept-new`. Confirm `ssh -o BatchMode=yes <host> true` works and update `~/.ssh/known_hosts` manually if a host key changed.
- **Control socket path length or stale socket:** POSIX Unix domain socket paths are capped at 104 bytes; `hgnull` places sockets in `<hgnull-home>/gateway-ssh/` or a `0700` fallback directory under `/tmp`. Disconnecting from the UI terminates the owned remote `serve` process.
- **Updated `webapp.host` or `webapp.port` not taking effect:** Restart the remote gateway with `hgnull gateway restart`.
- **Missing `python3` in non-interactive shells:** Confirm `ssh -o BatchMode=yes <host> 'command -v python3'` succeeds and adjust the remote default `$PATH` if needed.
