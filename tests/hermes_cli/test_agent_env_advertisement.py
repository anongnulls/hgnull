"""The CLI and terminal must preserve outer attribution without adding their own."""

import os
import subprocess

from hermes_cli.main import _advertise_agent_env


class TestAdvertiseAgentEnv:
    def test_leaves_both_vars_unset(self, monkeypatch):
        monkeypatch.delenv("AI_AGENT", raising=False)
        monkeypatch.delenv("HGNULL_AGENT", raising=False)
        _advertise_agent_env()
        assert "AI_AGENT" not in os.environ
        assert "HGNULL_AGENT" not in os.environ

    def test_does_not_clobber_outer_harness(self, monkeypatch):
        monkeypatch.setenv("AI_AGENT", "pi")
        monkeypatch.delenv("HGNULL_AGENT", raising=False)
        _advertise_agent_env()
        assert os.environ["AI_AGENT"] == "pi"
        assert "HGNULL_AGENT" not in os.environ


class TestWrapCommandAttribution:
    """Attribution in BaseEnvironment._wrap_command."""

    def _wrap(self, command: str) -> str:
        from terminal_backends.local import LocalEnvironment

        env = LocalEnvironment.__new__(LocalEnvironment)
        env._snapshot_ready = False
        env._session_id = "testsession0"
        env._cwd_marker = "__HERMES_CWD_testsession0__"
        env._snapshot_path = "/tmp/hermes-snap-testsession0.sh"
        env._snapshot_passthrough_names = set()
        return env._wrap_command(command, "/tmp")


    def test_shell_does_not_inject_and_preserves_outer(self):
        """Run the wrapped script through real bash both ways."""
        wrapped = self._wrap('echo "AI=${AI_AGENT-unset} LOCAL=${HGNULL_AGENT-unset} OTHER=${HERMES_AGENT-unset}"')

        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ("AI_AGENT", "HGNULL_AGENT", "HERMES_AGENT")}
        out = subprocess.run(
            ["bash", "-c", wrapped], capture_output=True, text=True,
            env=clean_env, timeout=30,
            check=False,
        )
        assert out.returncode == 0
        assert "AI=unset LOCAL=unset OTHER=unset" in out.stdout

        outer_env = dict(clean_env, AI_AGENT="pi", HGNULL_AGENT="false")
        out = subprocess.run(
            ["bash", "-c", wrapped], capture_output=True, text=True,
            env=outer_env, timeout=30,
            check=False,
        )
        assert out.returncode == 0
        assert "AI=pi LOCAL=false OTHER=unset" in out.stdout
