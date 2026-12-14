"""Disabled host libatomic installer stub for hgnull.

Never invokes sudo or host OS package managers (apt-get, dnf, yum, zypper, pacman, apk).
"""

from __future__ import annotations


def install_before_lock() -> None:
    """No-op in hgnull: never runs sudo or host package managers."""
    return


def try_install_libatomic() -> tuple[bool, str]:
    """No-op in hgnull: never runs sudo or host package managers."""
    return (
        False,
        "automatic host package installation is disabled in hgnull; install libatomic manually if required",
    )
