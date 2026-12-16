"""GitHub access detection uses only the existing CLI or process environment."""

from pathlib import Path
import shutil
import subprocess

import pytest


SKILL = Path(__file__).resolve().parents[2] / "skills/software-development/github"
HELPER = SKILL / "scripts/gh-env.sh"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="Bash required for the GitHub helper")


def _detect(tmp_path: Path, **settings):
    # Replace every external service with a shell fixture. No inherited auth.
    script = r"""
set -eu
gh() {
    case "$1" in
        auth) echo private-status; [[ $METHOD == gh ]] ;;
        api) echo example-user ;;
        *) exit 2 ;;
    esac
}
git() { echo "$REMOTE"; }
curl() {
    if [[ $* == *fixture-value* || $* != *'--variable %GITHUB_TOKEN'* ||
          $* != *'--expand-header Authorization: Bearer {{GITHUB_TOKEN}}'* ]]; then
        exit 2
    fi
    case "$METHOD:${!#}" in
        curl:https://api.github.com/user) echo '{"login":"api-user"}' ;;
        installation:https://api.github.com/installation/repositories\?per_page=1)
            echo '{"total_count":1,"repositories":[{"full_name":"org/project"}]}' ;;
        partial:*) echo '{"login":"api-user","repositories":[{"full_name":"org/project"}]}'; return 1 ;;
        malformed:*) echo '{"message":"Requires authentication"}' ;;
        *) return 1 ;;
    esac
}
source "$1"
echo "selected=$GH_AUTH_METHOD"
"""
    return subprocess.run(
        [BASH, "--noprofile", "--norc", "-c", script, "test", str(HELPER)],
        env={
            "HOME": str(tmp_path),
            "HGNULL_HOME": str(tmp_path),
            "METHOD": "none",
            "REMOTE": "git@github.com:org/project.git",
            **settings,
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_authentication_ignores_plaintext_sources(tmp_path):
    (tmp_path / ".env").write_text("GITHUB_TOKEN=fixture-value\n")
    (tmp_path / ".git-credentials").write_text("https://example:fixture-value@github.com\n")
    result = _detect(tmp_path, METHOD="curl")
    assert result.returncode != 0
    assert result.stdout == "GitHub Auth: none\n"
    assert result.stderr == ""


def test_prefer_authenticated_cli(tmp_path):
    result = _detect(tmp_path, METHOD="gh", GITHUB_TOKEN="fixture-value")
    assert result.returncode == 0
    assert result.stdout == "GitHub Auth: gh\nUser: example-user\nRepo: org/project\nselected=gh\n"
    assert result.stderr == ""


def test_environment_fallback_omits_authentication_data(tmp_path):
    result = _detect(
        tmp_path, METHOD="curl", GITHUB_TOKEN="fixture-value",
        REMOTE="https://example:fixture-value@github.com/org/project.git",
    )
    assert result.returncode == 0
    assert result.stdout == "GitHub Auth: curl\nUser: api-user\nselected=curl\n"
    assert result.stderr == ""


@pytest.mark.parametrize("value", ["", "invalid\nheader", "bad\rvalue", "bad value"])
def test_missing_or_malformed_environment_fails_closed(tmp_path, value):
    result = _detect(tmp_path, METHOD="curl", GITHUB_TOKEN=value)
    assert result.returncode != 0
    assert result.stdout == "GitHub Auth: none\n"
    assert result.stderr == ""


def test_rejected_authentication_fails_closed(tmp_path):
    result = _detect(tmp_path, GITHUB_TOKEN="fixture-value")
    assert result.returncode != 0
    assert result.stdout == "GitHub Auth: none\n"
    assert result.stderr == ""


def test_installation_access_without_a_user_login(tmp_path):
    result = _detect(tmp_path, METHOD="installation", GITHUB_TOKEN="fixture-value")
    assert result.returncode == 0
    assert result.stdout == "GitHub Auth: curl\nRepo: org/project\nselected=curl\n"
    assert result.stderr == ""


@pytest.mark.parametrize("method", ["curl", "installation"])
def test_cli_only_workflow_rejects_rest_only_access(tmp_path, method):
    result = _detect(tmp_path, METHOD=method, GITHUB_TOKEN="fixture-value", GH_REQUIRE_CLI="1")
    assert result.returncode != 0
    assert result.stdout == "GitHub Auth: none\n"
    assert result.stderr == ""


def test_cli_only_workflow_accepts_authenticated_cli(tmp_path):
    result = _detect(tmp_path, METHOD="gh", GH_REQUIRE_CLI="1")
    assert result.returncode == 0
    assert "selected=gh" in result.stdout
    assert result.stderr == ""


@pytest.mark.parametrize("method", ["malformed", "partial"])
def test_failed_responses_are_rejected(tmp_path, method):
    result = _detect(tmp_path, METHOD=method, GITHUB_TOKEN="fixture-value")
    assert result.returncode != 0
    assert result.stdout == "GitHub Auth: none\n"
    assert result.stderr == ""
