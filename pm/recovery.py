"""Offline fail-fast dependency recovery stub for hgnull.

Never runs online ``sync_venv(repair=True)`` or downloads packages automatically.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from pm.package import InstallError

STARTUP_IMPORTS = (
    ("ruamel.yaml", "ruamel.yaml", "YAML"),
    ("python-dotenv", "dotenv", "load_dotenv"),
    ("click", "click", "Command"),
    ("certifi", "certifi", "contents"),
    ("rich", "rich", "print"),
    ("cryptography", "cryptography.hazmat.bindings._rust", "openssl"),
    ("PyJWT", "jwt", "encode"),
    ("pydantic-core", "pydantic_core._pydantic_core", "SchemaValidator"),
    ("pydantic", "pydantic", "BaseModel"),
)

REBUILD_HEADROOM_BYTES = 256 * 1024 ** 2


def validate_environment(python: Path | list[str], *, env: dict, cwd: Path) -> None:
    """Run local startup import checks in the candidate interpreter (offline, zero network I/O)."""
    script = (
        "import importlib, importlib.metadata, pathlib, re, tomllib\n"
        "project = tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8-sig'))['project']\n"
        "required = {re.split(r'[\\[<>=!~; @]', dep, 1)[0].lower().replace('_', '-')\n"
        "            for dep in project.get('dependencies', [])}\n"
        f"checks = {STARTUP_IMPORTS!r}\n"
        "for distribution, module, attribute in checks:\n"
        "    try:\n"
        "        importlib.metadata.distribution(distribution)\n"
        "    except importlib.metadata.PackageNotFoundError:\n"
        "        if distribution.lower().replace('_', '-') in required:\n"
        "            raise\n"
        "        continue\n"
        "    loaded = importlib.import_module(module)\n"
        "    getattr(loaded, attribute)\n"
        "    if module == 'certifi':\n"
        "        bundle = pathlib.Path(loaded.where())\n"
        "        assert bundle.is_file() and bundle.stat().st_size >= 1024, 'CA bundle is missing'\n"
    )
    command = [str(python), "-I"] if isinstance(python, (str, Path)) else [*python]
    result = subprocess.run(
        [*command, "-c", script],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if result.returncode:
        raise InstallError("venv", f"startup validation failed: {result.stderr.strip()[-1000:]}")


def repair_dependencies(project_root: Path) -> None:
    """Offline fail-fast stub: never runs online ``sync_venv(repair=True)``."""
    raise InstallError(
        "venv",
        "automatic online dependency repair is disabled in hgnull (offline fail-fast)",
        "reinstall or repair your Python environment explicitly using your local package manager",
    )


def refresh_dependencies(project_root: Path) -> str:
    """Offline fail-fast stub: never runs online dependency sync on boot."""
    return "base"
