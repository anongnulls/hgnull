"""Executable lookup and launch-env policy for ``external_process`` (ACP) providers.

Use the configured executable or PATH. A desktop launch with a minimal PATH can use
the provider's explicit command override without searching other applications' homes."""

from __future__ import annotations

import os
from typing import Optional


def external_process_command(profile) -> str:
    """The command a launch uses: the first set ``process_command_env_vars`` override, else the profile's
    ``process_command``. ``profile`` may be None."""
    overrides = (os.getenv(var, "").strip() for var in (getattr(profile, "process_command_env_vars", ()) or ()))
    return next((v for v in overrides if v), "") or str(getattr(profile, "process_command", "") or "")


def resolve_external_process_command(command: str) -> Optional[str]:
    """Absolute path of the provider CLI ``command``, or ``None`` when nothing executable matches."""
    if not command:
        return None
    from hermes_platform.resolver import LookupContext, locate_command

    lookup = command
    if os.sep in command or (os.altsep and os.altsep in command):
        # An operator-configured relative path (./bin/agent) means the launch cwd, as it did
        # under shutil.which; anchor it so the resolver's absolute-only explicit check accepts it.
        lookup = os.path.abspath(os.path.expandvars(os.path.expanduser(command)))
    # An empty or relative PATH element must not let a workspace choose the binary.
    path = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    found = locate_command(lookup, LookupContext(path=path)).command
    return os.path.normpath(found[0]) if found else None


def external_process_launch_env_names() -> frozenset[str]:
    """Env names that choose an external-process provider's executable or argv, from every registered
    profile's ``process_command_env_vars`` and ``process_args_env_var``: executable authority, so the
    generic env writers (dashboard, MCP/connector installs, ``save_env_value``) must refuse them."""
    from providers import list_providers

    return frozenset(name for profile in list_providers() if profile.auth_type == "external_process"
                     for name in (*profile.process_command_env_vars, profile.process_args_env_var) if name)


def env_writer_launch_denylist() -> frozenset[str]:
    """:func:`external_process_launch_env_names` plus every left-core row's ``launch_env``: a plugin that is
    not loaded (absent, disabled, failed, quarantined) registers no profile to declare them."""
    from hermes_cli.left_core_migration import launch_env_names

    return external_process_launch_env_names() | launch_env_names()
