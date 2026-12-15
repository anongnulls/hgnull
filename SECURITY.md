# Security policy

## Reporting a vulnerability or unexpected network traffic

Report security vulnerabilities, credential leaks, or unexpected outbound network behavior privately via [GitHub Private Vulnerability Reporting (PVR)](https://github.com/tenignull/hgnull/security).

**Text-only report policy:** Submit plain-text reports only. Do **not** include external URLs/links, images, screenshots, archives, or binary attachments — reports containing external links, images, or binaries will not be opened.

- Include the Git commit SHA, operating system, affected component, minimal text-only reproduction steps using a synthetic workspace, expected behavior, and observed behavior.
- Omit personal filesystem paths, API keys, OAuth tokens, real chat transcripts, and raw packet captures from any report.
- If a credential may have been exposed, rotate or revoke it with the provider immediately.

## Source verification

`hgnull` is distributed strictly as source from `https://github.com/tenignull/hgnull` with zero prebuilt binaries or third-party registry packages. Verify signed Git tags locally with `git verify-tag` against the maintainer SSH signing key fingerprint:

`SHA256:yJPC2aYXhYq53vJzoT/TAvcXEIQxAEfV1hEb5jPm0Fs`

### Verify a fresh clone

Check the fingerprint above against a trusted copy obtained independently of this checkout. From the repository root, run the following in a POSIX shell with Git and OpenSSH installed. The temporary file applies only to these signature checks.

```sh
(
  set -eu
  signer="$(mktemp)"
  trap 'rm -f "$signer"' EXIT
  key='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIw/7uK1dRV5AJ9UHjxkVf4gKY8aUpnMCKWMz2HJaOJ5'
  printf '%s\n' "$key" | ssh-keygen -lf - | grep -F 'SHA256:yJPC2aYXhYq53vJzoT/TAvcXEIQxAEfV1hEb5jPm0Fs'
  printf 'tenignull %s\n' "$key" > "$signer"
  git -c gpg.ssh.allowedSignersFile="$signer" verify-tag hgnull-baseline
  git -c gpg.ssh.allowedSignersFile="$signer" verify-commit HEAD
  git merge-base --is-ancestor hgnull-baseline HEAD
)
```

The baseline tag authenticates the starting revision. Check the current commit separately before building. Stop if any check fails.

## Dependency checks

CI audits the pnpm workspace, the Nix native build tool and both Python lockfiles before installation. To repeat the checks locally, run these commands from the repository root with network access.

```sh
pnpm audit --audit-level=low
(cd nix/node-gyp && npm audit --package-lock-only --audit-level=low)
uv audit --locked
(cd pm && uv audit --locked)
```

These checks cover the locked workspace and packaging dependencies. They cannot see every dependency inside external tools.

The managed Node runtime omits npm and npx by default. Plugins can request npm separately. The optional npm 12.2.2 archive bundles tar 7.5.22, glob 13.0.6 and minimatch 10.2.5, which have published security advisories. Keep npm disabled unless required and avoid using it with untrusted packages, archives or registries. Check the dependencies inside a replacement archive before relying on an npm version change.

After updating the checkout and rebuilding, run `hgnull pm install chromium` if you use the managed browser. This refreshes Chrome for Testing even when the Playwright directory name stays the same. If you configured `browser.executable_path`, update that browser separately.

If you use the optional managed GitHub CLI, run `hgnull pm install gh` after rebuilding. The 2.107.0 release updates the bundled Go runtime and dependencies. Its `golang.org/x/net` 0.63.0 still matches [GO-2026-7051](https://pkg.go.dev/vuln/GO-2026-7051) and [GO-2026-7052](https://pkg.go.dev/vuln/GO-2026-7052). A version match alone does not establish whether the CLI uses the affected code.

## Operational guidance

- **Isolate experimental runs:** Point `HGNULL_HOME` to a temporary directory when testing untrusted repositories, skills, or prompts.
- **Protect local profiles and launch links:** `~/.hgnull` stores configuration, session history, and auth tokens; one-use dashboard launch URLs act as session credentials and should not be shared or logged.
- **Keep listeners on loopback:** Keep the local web dashboard and API server bound to `127.0.0.1` and use SSH port forwarding (`ssh -L`, see [docs/SSH.md](docs/SSH.md)) instead of exposing unauthenticated ports on a network.
- **Review active integrations:** Messaging gateways, cron jobs, MCP servers, and browser automation can initiate external network traffic outside interactive turns. See [PRIVACY_AUDIT.md](PRIVACY_AUDIT.md) for the exact scope and limits of application-level egress checks.
