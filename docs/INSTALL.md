# Installing and building `hgnull` from source

`hgnull` is built locally from a Git checkout. There are no prebuilt installers, published PyPI/npm fork packages, or background auto-updaters (updates are strictly manual via Git and `just install`, or manual `hgnull update`).

A local build produces the Python CLI and FastAPI server (`.venv`), the Node/Ink terminal UI (`ui-tui/dist`), the React web bundle (`hermes_cli/web_dist`), the bundled `packages/browser-harness-gnull` package, and on macOS a native Cocoa/WKWebView app (`dist/hgnull.app`).

## 1. Prerequisites

### All platforms
- Git and Bash
- `just` **1.59.0**
- Python **3.14.11**
- `uv` **0.13.15**
- Node.js **26.15.0**
- `pnpm` **12.29.0**
- Network access during `just install` to fetch locked Python (`uv.lock`) and Node (`pnpm-lock.yaml`) dependencies

### macOS (14 or later)
- Xcode Command Line Tools (`xcode-select --install`, providing `clang`, `strip`, `codesign`, `xcrun actool`, `qlmanage`, `sips`, `iconutil`)
- `sandbox-exec`

### Linux
- GCC (`build-essential`), `iproute2`, `util-linux`, `strace`
- Unprivileged user and network namespace support (`unshare -Urn`) for `just test-egress`
- On Debian or Ubuntu:
  ```sh
  sudo apt-get update
  sudo apt-get install -y --no-install-recommends build-essential iproute2 util-linux strace
  ```

## 2. Building and installing

### Existing clones

Git keeps the original remote URL after a repository transfer or rename. Before updating or migrating an existing checkout, run `git remote -v` in the repository. If `origin` has one fetch URL and points to a previous location of the official repository, change it to the current address. Leave personal forks and mirrors intact.

```sh
git remote set-url origin https://github.com/heuraxiom/hgnull.git
git remote -v
```

For SSH, use `git@github.com:heuraxiom/hgnull.git` instead. Check both fetch and push URLs. If `origin` has exactly one explicit push URL and it points to the same official repository, update it with `git remote set-url --push origin <url>`. For multiple fetch or push URLs, use `git config --local --edit` to change only the affected entries. The updater and migration tool use the current repository address to recognize official checkouts. These commands leave local branches and uncommitted changes intact.

After verifying the address, fetch `main` into its tracking ref. This also works for narrow clones that normally fetch another branch.

```sh
git fetch origin refs/heads/main:refs/remotes/origin/main
```

If Git refuses the fetch, preserve the checkout and investigate the branch history before proceeding.

Migration keeps the checkout unless the last fetch confirms that official `main` contains the commits reachable from `HEAD`, local branches and tags. Before allowing deletion, close editors and stop Git jobs, builds and other writers until migration finishes. The migration lock only coordinates migrations. This requirement also applies to `--yes` and scripted migrations. Use `--keep-checkout` if the checkout cannot stay idle or you need custom refs or other local history.

A downgrade warning blocks checkout deletion, including with `--yes`. If a profile has a state database, automatic deletion also requires a matching source and bundle commit and a readable, matching schema. Equal schema versions alone cannot establish support for all session operations. Keep the source installation as a fallback until you have verified the operations you use in each affected profile.

Branch updates and checks use `origin` by default. An existing `upstream` remote does not authorize updates from a second repository. On a fork, verify the upstream URL, then use `hgnull update --sync-upstream` to allow a fast-forward from `upstream/main` for that run. Check both sources first. Run `hgnull update --check --branch main` for `origin/main` and `hgnull update --check --branch main --sync-upstream` for `upstream/main`. Each check reports on one remote.

Publishing fork changes requires separate confirmation of the commit and push destination. With `--yes`, `--gateway`, a paused gateway, `GIT_CONFIG` set, different fetch and push URLs, multiple push URLs, URL rewrite rules or an unsupported address, the updater leaves publication to you.

### Fresh clones

Clone the repository and run the install and verification recipes from the repository root:

```sh
git clone https://github.com/heuraxiom/hgnull.git
cd hgnull
just install
just check
```

What each recipe runs:
- `just install` executes `uv sync --locked --no-dev --compile-bytecode`, installs Node workspace packages with `CI=true LEFTHOOK=0 pnpm install --frozen-lockfile`, builds the web dashboard and TUI (`pnpm build`), builds `dist/hgnull.app` on macOS (`node scripts/build-macos-app.mjs`), checks that `.venv/bin/hgnull` and `.venv/bin/hgnull-acp` are executable, and optionally links the CLIs or copies the macOS `.app` when destination variables are set.
- `just build` compiles the web and TUI bundles (`pnpm build`) and, on macOS, rebuilds `dist/hgnull.app`.
- `just check` runs `just build`, `just audit-privacy`, and `just test-egress` (with `HGNULL_REQUIRE_OS_SANDBOX=1`).

### Optional CLI links and macOS app installation

By default, `just install` keeps all outputs inside the checkout. To symlink `hgnull` and `hgnull-acp` into your `PATH` or copy the macOS `.app` bundle, set unused destination directories before running `just install`:

```sh
HGNULL_BIN_DIR="$HOME/.local/bin" \
HGNULL_APP_INSTALL_DIR="$HOME/Applications" \
just install
```

Supported install environment variables:
- `HGNULL_BIN_DIR` — symlinks `"$HGNULL_BIN_DIR/hgnull"` and `"$HGNULL_BIN_DIR/hgnull-acp"` to `"$PWD/.venv/bin/hgnull"` and `"$PWD/.venv/bin/hgnull-acp"`. Existing files or differing symlinks are never overwritten.
- `HGNULL_APP_INSTALL_DIR` (macOS only) — copies `dist/hgnull.app` to `"$HGNULL_APP_INSTALL_DIR/hgnull.app"`. Existing paths (including broken symlinks) are never overwritten.
- `HGNULL_SKIP_APP_INSTALL=1` — skips copying the macOS `.app` even when `HGNULL_APP_INSTALL_DIR` is set.
- `HGNULL_CODESIGN_IDENTITY` — optional macOS signing identity (defaults to `-` ad-hoc signing).
- `HGNULL_TEST_PYTHON` — optional Python interpreter override for `just test-egress` (defaults to `.venv/bin/python`).

**Checkout location note:** Both the `HGNULL_BIN_DIR` symlinks and `hgnull.app` (`Contents/Helpers/hgnull` invokes `"$PWD/.venv/bin/python"`) require the checkout and its `.venv` to remain at the same path, even if `hgnull.app` was copied elsewhere.

### Optional ACP editor-integration dependency

To install the optional Agent Client Protocol extra for `.venv/bin/hgnull-acp`:

```sh
uv sync --locked --no-dev --extra acp
```

Because `just install` runs `uv sync --locked --no-dev --compile-bytecode`, re-run the `--extra acp` sync afterward if you need the ACP extra retained.

## 3. Outputs and launch commands

| Surface | Output path | Launch command |
| :--- | :--- | :--- |
| Python CLI | `.venv/bin/hgnull` | `.venv/bin/hgnull --cli` |
| Interactive TUI | `.venv/bin/hgnull` + `ui-tui/dist/` | `.venv/bin/hgnull --tui` |
| Browser dashboard | `.venv/bin/hgnull` + `hermes_cli/web_dist/` | `.venv/bin/hgnull webapp` |
| ACP adapter | `.venv/bin/hgnull-acp` | `.venv/bin/hgnull-acp` |
| macOS Cocoa/WKWebView `.app` | `dist/hgnull.app` | `open dist/hgnull.app` (or `.venv/bin/hgnull desktop`) |

Quick launch from the repository root:

```sh
export PATH="$PWD/.venv/bin:$PATH"
hgnull --version
hgnull --tui
# Browser dashboard:
hgnull webapp
# macOS native app:
if [ "$(uname -s)" = Darwin ]; then open dist/hgnull.app; fi
```

`hgnull desktop` launches `dist/hgnull.app` by default, or `"$HGNULL_APP_INSTALL_DIR/hgnull.app"` when `HGNULL_APP_INSTALL_DIR` is set.

Runtime environment variables:
- `HGNULL_HOME` — isolated profile directory (default: `~/.hgnull`).
- `HGNULL_STRICT_EGRESS=1` — restricts covered network calls to loopback and allowlisted hosts.
- `HGNULL_ALLOWED_EGRESS_HOSTS` — comma-separated list of allowed hostnames or domain suffixes.
- `ERR_HGNULL_EGRESS_BLOCKED` — error code raised when a covered request is blocked.

## 4. Verifying a build

After installing or rebuilding, run:

```sh
just check
.venv/bin/hgnull --version
```

On macOS, you can also verify the app bundle signature and native launcher self-test:

```sh
test -x dist/hgnull.app/Contents/MacOS/hgnull-app
codesign --verify --deep --strict dist/hgnull.app
dist/hgnull.app/Contents/MacOS/hgnull-app --self-test
```

If you copied the bundle into `HGNULL_APP_INSTALL_DIR`, verify that copy with `codesign --verify --deep --strict "$HGNULL_APP_INSTALL_DIR/hgnull.app"` as well.

You can also run the individual check stages on their own:
- `just audit-privacy` — static manifest, lockfile, dependency, and compiled-asset checks.
- `just test-egress` — runtime egress guard and OS-sandbox (`sandbox-exec` / `unshare -Urn`) checks.

## 5. Updating and rebuilding

Pull new commits and rebuild locally:

```sh
git pull --ff-only
just install
just check
```

When Python and Node lockfiles have not changed, `just build` rebuilds the frontend bundles and (on macOS) `dist/hgnull.app` without re-syncing dependencies.

To update a previously copied bundle in `HGNULL_APP_INSTALL_DIR` on macOS, quit the running app, remove the old copy, and reinstall:

```sh
rm -rf "$HGNULL_APP_INSTALL_DIR/hgnull.app"
HGNULL_APP_INSTALL_DIR="$HGNULL_APP_INSTALL_DIR" node scripts/build-macos-app.mjs --install
```

## 6. Uninstalling

`hgnull` does not edit shell startup files, macOS Keychain entries, or LaunchAgents. To uninstall:

1. Quit any running `hgnull.app`, TUI, or gateway/webapp process.
2. Remove any symlinks created in `HGNULL_BIN_DIR`:
   ```sh
   rm -f "${HGNULL_BIN_DIR:-$HOME/.local/bin}/hgnull" "${HGNULL_BIN_DIR:-$HOME/.local/bin}/hgnull-acp"
   ```
3. Remove any copied macOS `.app` bundle (for example `"$HGNULL_APP_INSTALL_DIR/hgnull.app"`).
4. Delete the cloned `hgnull` checkout (including `.venv/`).
5. Optionally remove profile data (default `~/.hgnull`, or `$HGNULL_HOME`):
   ```sh
   rm -rf "${HGNULL_HOME:-$HOME/.hgnull}"
   ```

## 7. Troubleshooting

- **`uv sync` fails on Python version:** `.python-version` pins Python **3.14.11**. Make sure Python 3.14.11 is installed and visible to `uv` (`uv python list`).
- **`FAIL: Built hgnull web bundle not found at hermes_cli/web_dist/index.html`:** Run `just build` (or `pnpm build`) before running `scripts/build-macos-app.mjs` directly.
- **`Missing runtime. Run 'just install' first.`:** `dist/hgnull.app` expects `.venv/bin/python` from `just install`.
- **`Refusing to overwrite ...` during `just install`:** Remove the pre-existing symlink or `.app` bundle first, or choose a different target directory.
- **Copied `hgnull.app` fails after moving the repo:** Rebuild from the new checkout location so `Contents/Helpers/hgnull` points at the updated `.venv/bin/python`.
- **`just test-egress` fails on Linux with namespace errors:** `just test-egress` enables `HGNULL_REQUIRE_OS_SANDBOX=1` and needs `unshare -Urn`, `iproute2`, and `strace`. Confirm unprivileged user namespaces are enabled in your kernel/AppArmor configuration.
