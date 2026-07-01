"""Repository file inventory.

Enumerates the files that make up a repository, either from git's index
(the tracked set) or by walking the filesystem when git is unavailable or
undesired. All results are POSIX-style paths relative to the repo root and
are returned sorted, so callers get a deterministic listing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import AbstractSet, List, Union

# Directories that are skipped in addition to anything git already ignores.
# Mirrors the ``ignored_paths`` set from the design (§6): vendored, generated,
# and tooling directories that would otherwise flood the map.
DEFAULT_IGNORES = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
        "vendor",
        "third_party",
        "target",
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        "__pycache__",
    }
)


def _top_level_dir(rel_posix: str) -> str:
    """Return the first path segment of a POSIX-style relative path."""
    return rel_posix.split("/", 1)[0]


def _list_git(root: Path, ignored: AbstractSet[str]) -> List[str]:
    """List tracked files via ``git ls-files``, dropping ignored top-level dirs."""
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-files"],
        capture_output=True,
        text=True,
    )
    files: List[str] = []
    for raw in proc.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        # git already emits forward slashes, but normalize defensively.
        rel = line.replace("\\", "/")
        if _top_level_dir(rel) in ignored:
            continue
        files.append(rel)
    return sorted(set(files))


def _list_plain(root: Path, ignored: AbstractSet[str]) -> List[str]:
    """List files by walking the filesystem, skipping ignored and ``.git`` dirs."""
    root = root.resolve()
    files: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune ignored directories in place so os.walk does not descend into them.
        dirnames[:] = sorted(d for d in dirnames if d not in ignored and d != ".git")
        base = Path(dirpath)
        for name in filenames:
            rel = base.joinpath(name).relative_to(root)
            files.append(rel.as_posix())
    return sorted(set(files))


def list_files(
    root: Union[str, "os.PathLike[str]"],
    *,
    plain_dir: bool = False,
    ignored: AbstractSet[str] = DEFAULT_IGNORES,
) -> List[str]:
    """Return the repository's files as sorted, POSIX, root-relative paths.

    Args:
        root: Repository root directory.
        plain_dir: When ``True``, walk the filesystem and make **no** git
            calls whatsoever. When ``False`` (default), use ``git ls-files``.
        ignored: Top-level directory names to exclude (see ``DEFAULT_IGNORES``).

    Returns:
        Sorted list of file paths relative to ``root`` using ``/`` separators.
        The repo-root prefix is never included.
    """
    root_path = Path(root)
    if plain_dir:
        return _list_plain(root_path, ignored)
    return _list_git(root_path, ignored)
