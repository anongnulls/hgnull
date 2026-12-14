"""Git is intentionally unpinned in pm/lock.json (hosts use system git)."""

from pm.lock import Lockfile
from pm.packages import Git
from pm.paths import lockfile_path


def test_git_is_optional_and_unpinned_in_lockfile():
    """PortableGit is intentionally excluded from pm/lock.json; hosts provide git."""
    package = Git()
    assert package.optional is True
    lock = Lockfile(lockfile_path())
    assert lock.version(package.name) is None
    for target in ("win32-x64", "win32-arm64"):
        assert lock.artifacts(package.name, target) == []
