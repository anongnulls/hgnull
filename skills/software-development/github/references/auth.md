# GitHub authentication

Use the GitHub CLI with an existing authenticated session. It also honors
credentials supplied by the process environment. Keep Git credentials
separate from API access. Never copy secrets from Git or application files
and never place them in commands, remote URLs, chat, logs, or scripts.

## Check existing access

Set `GITHUB_SKILL_DIR` to the absolute path of this trusted GitHub skill.
Preserve the target repository as the working directory for remote detection.

```bash
source "${GITHUB_SKILL_DIR:?Set the trusted GitHub skill directory}/scripts/gh-env.sh" || exit 1
```

For issue-to-PR delivery and other CLI-dependent workflows, prefix the
`source` command with `GH_REQUIRE_CLI=1` to disable REST fallback.

- `GH_AUTH_METHOD=gh` selects GitHub CLI commands, including `gh api`.
- `GH_AUTH_METHOD=curl` selects the REST examples. This requires curl 8.3+,
  Python 3 and an existing exported `GITHUB_TOKEN`. Curl expands the header
  internally so the value stays out of command arguments. Send authenticated
  requests only to the intended GitHub API endpoint.
- `GH_AUTH_METHOD=none` returns failure. Stop before any authenticated operation.

The helper checks user access with `GET /user`. For installation tokens it
can instead verify access through `GET /installation/repositories`. A login
is optional. Leave `GH_USER` empty for installation credentials and avoid
commands requiring a personal account. Confirm authorization for the intended
repository separately.

The helper exports account and repository metadata when available. It
recognizes plain GitHub.com HTTPS and SSH origin URLs. Confirm the target
owner and repository before making changes.

## If authentication fails

Ask the user to sign in through the GitHub CLI in their own trusted session
or arrange a scoped environment credential through their existing secret
manager. Retry the check after access is configured. If no approved method
is available, continue local Git work and report which remote steps are blocked.

For Git transport, use an existing SSH setup or a secure credential helper.
If a push fails, confirm that the selected account has write access and that
the target branch permits the operation. Leave the user's credential storage,
SSH keys, Git remotes and global configuration unchanged.
