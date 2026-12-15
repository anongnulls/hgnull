#!/usr/bin/env bash
# Source this file in Bash to detect existing GitHub.com access.
# A nonzero status means no usable authentication was found.
# Never import credentials from a file or return them to the caller.

GH_AUTH_METHOD=none
GH_USER=""
GH_OWNER=""
GH_REPO=""
GH_OWNER_REPO=""

if command -v gh >/dev/null && gh auth status --hostname github.com >/dev/null 2>&1; then
    GH_AUTH_METHOD=gh
    GH_USER=$(gh api --hostname github.com user --jq '.login' 2>/dev/null) || GH_USER=""
else
    # curl 8.3+ can expand an existing environment variable internally.
    # Reject header delimiters and keep the value out of command arguments.
    case ${GITHUB_TOKEN:-} in
        ''|*[!a-zA-Z0-9._-]*) ;;
        *)
            if GH_USER=$(curl --disable --fail --silent --variable %GITHUB_TOKEN \
                --expand-header 'Authorization: Bearer {{GITHUB_TOKEN}}' \
                https://api.github.com/user 2>/dev/null |
                python3 -c 'import json, sys; login = json.load(sys.stdin)["login"]; print(login if isinstance(login, str) else "")' 2>/dev/null) &&
                [[ $GH_USER =~ ^[a-zA-Z0-9_-]+$ ]]; then
                GH_AUTH_METHOD=curl
            else
                GH_USER=""
            fi
            ;;
    esac
fi

if [[ $GH_AUTH_METHOD != none ]]; then
    # Only accept a plain owner/repository pair from a known GitHub remote.
    GH_OWNER_REPO=$(git remote get-url origin 2>/dev/null |
        sed -nE 's#^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)([a-zA-Z0-9_-]+/[a-zA-Z0-9._-]+)$#\2#p' |
        sed 's/\.git$//') || GH_OWNER_REPO=""
    GH_OWNER=${GH_OWNER_REPO%/*}
    GH_REPO=${GH_OWNER_REPO#*/}
fi

export GH_AUTH_METHOD GH_USER GH_OWNER GH_REPO GH_OWNER_REPO
echo "GitHub Auth: $GH_AUTH_METHOD"
[[ -n $GH_USER ]] && echo "User: $GH_USER"
[[ -n $GH_OWNER_REPO ]] && echo "Repo: $GH_OWNER_REPO"
[[ $GH_AUTH_METHOD != none ]]
