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

## Operational guidance

- **Isolate experimental runs:** Point `HGNULL_HOME` to a temporary directory when testing untrusted repositories, skills, or prompts.
- **Protect local profiles and launch links:** `~/.hgnull` stores configuration, session history, and auth tokens; one-use dashboard launch URLs act as session credentials and should not be shared or logged.
- **Keep listeners on loopback:** Keep the local web dashboard and API server bound to `127.0.0.1` and use SSH port forwarding (`ssh -L`, see [docs/SSH.md](docs/SSH.md)) instead of exposing unauthenticated ports on a network.
- **Review active integrations:** Messaging gateways, cron jobs, MCP servers, and browser automation can initiate external network traffic outside interactive turns. See [PRIVACY_AUDIT.md](PRIVACY_AUDIT.md) for the exact scope and limits of application-level egress checks.
