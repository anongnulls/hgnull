---
name: github
description: "GitHub via gh CLI: PRs, issues, reviews, repos, auth."
version: 2.0.0
author: Ben Barclay (benbarclay), hgnull
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [github, gh, git, pull-requests, issues, code-review, repos, auth, ci]
    category: software-development
    related_skills: [codebase-inspection, requesting-code-review]
---

# GitHub

Work GitHub end to end with the `gh` CLI (REST fallback where noted): auth,
issues, the PR lifecycle, issue-to-PR delivery, code review, and repo
management. This skill consolidates six former skills; each workflow lives
complete in its reference file — ALWAYS read the matching reference before
starting that workflow, the body below only routes.

## Routing

| Task | Read first |
|---|---|
| Auth broken / new machine / token or SSH setup / gh login | `references/auth.md` |
| Create, triage, label, assign, close issues | `references/issues.md` |
| Branch, commit, open PR, watch CI, merge | `references/pr-workflow.md` |
| Carry an ISSUE to a verified PR (full delivery loop) | `references/issue-to-pr.md` |
| Review someone's PR: diffs, inline comments, verdict | `references/code-review.md` |
| Clone/create/fork repos, remotes, releases | `references/repo-management.md` |

Supporting assets: `scripts/gh-env.sh` (authentication check), `templates/` (PR bodies, bug report, feature request),
`references/ci-troubleshooting.md`, `references/conventional-commits.md`,
`references/github-api-cheatsheet.md`, `references/review-output-template.md`.

## Core discipline (applies to every workflow)

- Check access with `scripts/gh-env.sh` as described in `references/auth.md`.
  Use `GH_REQUIRE_CLI=1` for issue-to-PR delivery and any workflow that
  requires `gh`. Stop if the check fails.
- Use `gh` when selected. The curl fallback is available for documented
  REST workflows with curl 8.3+, Python 3 and an exported `GITHUB_TOKEN`.
  Never inspect or copy credential files.
- Read the full issue or PR and all comments before writing. Use `gh issue
  view --comments` or `gh pr view --comments`, or fetch the corresponding
  REST resources and all pages of comments, reviews and review threads.
- Check for duplicates with `gh pr list --search`, `gh issue list --search`
  or the authenticated issue and PR search API before creating anything.

## Verification

- Use fresh reads for every claim about remote state. Authentication alone
  establishes neither access to the target nor completion of any operation.
- With `gh`, check CI with `gh pr checks` and verify merges using `gh pr view`
  with `state,mergedAt`.
- With curl, fetch the PR and check both commit statuses and check runs
  for its current head SHA using `references/pr-workflow.md`. Verify
  `merged` and `merged_at` on the PR before reporting a merge.
- Apply the workflow’s completion criteria. Report missing permissions,
  incomplete checks and unavailable evidence explicitly.
