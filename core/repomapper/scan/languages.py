"""Language detection and line-of-code statistics.

Classifies files by programming language from their extension (or, for a few
well-known extensionless files, their basename) and aggregates per-language
file counts and total lines of code. Binary files are skipped and never
counted toward LOC.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Iterable, Union

StrPath = Union[str, "os.PathLike[str]"]

# Extension (without the leading dot, lowercased) -> language name.
EXT_LANG: Dict[str, str] = {
    "py": "python",
    "js": "javascript",
    "jsx": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "go": "go",
    "rs": "rust",
    "java": "java",
    "rb": "ruby",
    "php": "php",
    "cs": "csharp",
    "kt": "kotlin",
    "swift": "swift",
    "c": "c",
    "h": "c",
    "cc": "cpp",
    "cpp": "cpp",
    "hpp": "cpp",
    "sh": "shell",
    "yaml": "yaml",
    "yml": "yaml",
    "toml": "toml",
    "json": "json",
    "md": "markdown",
}

# Exact basename (extensionless, well-known files) -> language name.
BASENAME_LANG: Dict[str, str] = {
    "Dockerfile": "dockerfile",
    "Makefile": "make",
}

# Fallback bucket for anything we do not recognize.
OTHER = "other"

# Bytes sampled when sniffing a file for binary content.
_BINARY_SNIFF_BYTES = 8 * 1024  # 8 KB


def detect_language(path: str) -> str:
    """Classify ``path`` by language.

    Resolution order: file extension (case-insensitive), then exact basename
    for well-known extensionless files (``Dockerfile``, ``Makefile``).
    Unrecognized files return ``"other"``.
    """
    name = Path(path).name
    suffix = Path(name).suffix  # includes leading dot, empty if none
    if suffix:
        ext = suffix[1:].lower()
        lang = EXT_LANG.get(ext)
        if lang is not None:
            return lang
        return OTHER
    return BASENAME_LANG.get(name, OTHER)


def _is_binary(path: Path) -> bool:
    """Return ``True`` if ``path`` contains a NUL byte in its first 8 KB."""
    try:
        with open(path, "rb") as handle:
            chunk = handle.read(_BINARY_SNIFF_BYTES)
    except OSError:
        return True
    return b"\x00" in chunk


def _count_lines(path: Path) -> int:
    """Count newline bytes in ``path``; return 0 if unreadable."""
    try:
        with open(path, "rb") as handle:
            return handle.read().count(b"\n")
    except OSError:
        return 0


def language_stats(root: StrPath, files: Iterable[str]) -> Dict[str, Dict[str, int]]:
    """Aggregate per-language ``{files, loc}`` counts over ``files``.

    ``files`` are POSIX-style paths relative to ``root``. Each file is
    classified via :func:`detect_language`; binary files still count toward
    ``files`` but contribute ``0`` to ``loc``. The returned mapping is sorted by
    language name for deterministic output.
    """
    root_path = Path(root)
    stats: Dict[str, Dict[str, int]] = {}
    for rel in files:
        lang = detect_language(rel)
        abs_path = root_path.joinpath(rel)
        entry = stats.setdefault(lang, {"files": 0, "loc": 0})
        entry["files"] += 1
        if not _is_binary(abs_path):
            entry["loc"] += _count_lines(abs_path)
    return {lang: stats[lang] for lang in sorted(stats)}
