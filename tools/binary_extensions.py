"""File-extension helpers for identifying non-text binaries, SQLite files, and opaque containers."""

from __future__ import annotations

from pathlib import PurePosixPath

# Standard binary media, archive, font, executable, bytecode, and database suffixes.
# PDF is handled separately by document extraction and write-guard logic.
_BINARY_EXTENSION_GROUPS: dict[str, tuple[str, ...]] = {
    "raster_image": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".avif", ".heic"),
    "video": (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".wmv", ".flv"),
    "audio": (".mp3", ".wav", ".flac", ".ogg", ".opus", ".aac", ".m4a", ".aiff", ".wma"),
    "archive": (".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".iso"),
    "native_binary": (".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".obj", ".a", ".lib", ".msi", ".deb", ".rpm"),
    "bytecode_vm": (".pyc", ".pyo", ".class", ".jar", ".war", ".ear", ".wasm", ".node"),
    "font": (".woff", ".woff2", ".ttf", ".otf", ".eot"),
    "database": (".db", ".sqlite", ".sqlite3", ".mdb"),
    "office_container": (".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".epub"),
}

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    ext for group in _BINARY_EXTENSION_GROUPS.values() for ext in group
)

# Container document formats where raw plain-text writes would corrupt the package structure.
OPAQUE_DOCUMENT_EXTENSIONS: frozenset[str] = frozenset({
    ".doc", ".docm", ".docx",
    ".xls", ".xlsb", ".xlsm", ".xlsx",
    ".ppt", ".pptm", ".pptx", ".pps", ".ppsm", ".ppsx", ".pot",
    ".odt", ".ods", ".odp",
    ".epub", ".rtf",
})

_SQLITE_EXTS: frozenset[str] = frozenset({".db", ".sqlite", ".sqlite3"})
_SQLITE_SIDECAR_TAILS: tuple[str, ...] = ("-wal", "-shm", "-journal")


def _normalized_suffix(path: str) -> str:
    """Return the lowercase final extension of *path* (normalizing backslashes)."""
    return PurePosixPath(path.replace("\\", "/")).suffix.lower()


def _strip_sqlite_sidecar(suffix: str) -> str | None:
    """If *suffix* is a SQLite journal sidecar extension, return the underlying DB extension."""
    for tail in _SQLITE_SIDECAR_TAILS:
        if suffix.endswith(tail):
            base = suffix[: -len(tail)]
            if base in _SQLITE_EXTS:
                return base
    return None


def is_sqlite_database(path: str) -> bool:
    """Return True when *path* targets a primary SQLite database file."""
    return _normalized_suffix(path) in _SQLITE_EXTS


def is_sqlite_sidecar(path: str) -> bool:
    """Return True when *path* targets a SQLite WAL, SHM, or rollback journal sidecar."""
    return _strip_sqlite_sidecar(_normalized_suffix(path)) is not None


def has_binary_extension(path: str) -> bool:
    """Return True when *path* uses a non-text binary extension or SQLite sidecar."""
    suffix = _normalized_suffix(path)
    return (_strip_sqlite_sidecar(suffix) or suffix) in BINARY_EXTENSIONS


def has_opaque_document_extension(path: str) -> bool:
    """Return True when *path* refers to an opaque binary/zip document container."""
    suffix = _normalized_suffix(path)
    return (_strip_sqlite_sidecar(suffix) or suffix) in OPAQUE_DOCUMENT_EXTENSIONS


def is_pdf_path(path: str) -> bool:
    """Return True when *path* has a ``.pdf`` extension (case-insensitive)."""
    return _normalized_suffix(path) == ".pdf"
