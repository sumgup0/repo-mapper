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
    stats: dict[str, dict[str, int]] = {}
    for rel in files:
        lang = detect_language(rel)
        abs_path = root_path.joinpath(rel)
        entry = stats.setdefault(lang, {"files": 0, "loc": 0})
        entry["files"] += 1
        if not is_binary(abs_path):
            entry["loc"] += count_lines(abs_path)
    return {lang: stats[lang] for lang in sorted(stats)}
