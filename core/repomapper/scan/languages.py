"""Language detection and line-of-code statistics.

Classifies files by programming language from their extension (or, for a few
well-known extensionless files, their basename) and aggregates per-language
file counts and total lines of code. Binary files are skipped and never
counted toward LOC.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import Union

from .fsutil import count_lines, is_binary

StrPath = Union[str, "os.PathLike[str]"]

# Extension (without the leading dot, lowercased) -> language name.
EXT_LANG: dict[str, str] = {
    "py": "python",
    "js": "javascript",
    "jsx": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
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
BASENAME_LANG: dict[str, str] = {
    "Dockerfile": "dockerfile",
    "Makefile": "make",
}

# Fallback bucket for anything we do not recognize.
OTHER = "other"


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


def language_stats(root: StrPath, files: Iterable[str]) -> dict[str, dict[str, int]]:
    """Aggregate per-language ``{files, loc}`` counts over ``files``.

    ``files`` are POSIX-style paths relative to ``root``. Each file is
    classified via :func:`detect_language`; binary files still count toward
    ``files`` but contribute ``0`` to ``loc``. The returned mapping is sorted by
    language name for deterministic output.
    """
    root_path = Path(root)
    return language_totals((rel, file_loc(root_path.joinpath(rel))) for rel in files)


def file_loc(path: StrPath) -> int:
    """The line count of a text file, ``0`` for a binary or unreadable one."""
    return 0 if is_binary(path) else count_lines(path)


def language_totals(files: Iterable[tuple[str, int]]) -> dict[str, dict[str, int]]:
    """Per-language ``{files, loc}`` over ``(path, loc)`` pairs, sorted by language.

    Apart from ``language_stats`` so a caller that already holds each file's
    line count does not read every file a second time to get the totals.
    """
    stats: dict[str, dict[str, int]] = {}
    for rel, loc in files:
        entry = stats.setdefault(detect_language(rel), {"files": 0, "loc": 0})
        entry["files"] += 1
        entry["loc"] += loc
    return {lang: stats[lang] for lang in sorted(stats)}
