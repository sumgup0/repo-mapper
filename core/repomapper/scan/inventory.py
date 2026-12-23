"""Repository file inventory.

Enumerates the files that make up a repository, either from git's index
(the tracked set) or by walking the filesystem when git is unavailable or
undesired. All results are POSIX-style paths relative to the repo root and
are returned sorted, so callers get a deterministic listing.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Set as AbstractSet
from pathlib import Path

from .gitcmd import GitNotFoundError, run_git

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


class GitInventoryError(RuntimeError):
    """Raised when ``git ls-files`` fails; never silently swallowed."""


class GitUnavailableError(GitInventoryError):
    """git itself could not be found or started, whatever the directory holds."""


def _is_ignored_path(rel_posix: str, ignored: AbstractSet[str]) -> bool:
    """True if any *directory* segment of a relative path is ignored.

    Only the leading directory segments are considered (the final segment is
    the filename), so a file named like an ignored directory is never dropped.
    """
    return any(seg in ignored for seg in rel_posix.split("/")[:-1])


def _list_git(root: Path, ignored: AbstractSet[str]) -> list[str]:
    """List tracked files via ``git ls-files -z``, dropping ignored dir segments.

    Uses ``-z`` (NUL-delimited) framing and byte output so filenames with
    spaces or non-ASCII characters round-trip exactly.
    """
    try:
        proc: subprocess.CompletedProcess[bytes] = run_git(root, ["ls-files", "-z"])
    except (GitNotFoundError, OSError) as exc:
        raise GitUnavailableError(str(exc)) from exc
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip()
        raise GitInventoryError(message or "git ls-files failed")
    files: list[str] = []
    for raw in proc.stdout.split(b"\x00"):
        if not raw:
            continue  # drop the empty trailing chunk after the final NUL
        # git already emits forward slashes, but normalize defensively.
        rel = raw.decode("utf-8", "surrogateescape").replace("\\", "/")
        if _is_ignored_path(rel, ignored):
            continue
        files.append(rel)
    return sorted(set(files))


def _list_plain(root: Path, ignored: AbstractSet[str]) -> list[str]:
    """List files by walking the filesystem, skipping ignored and ``.git`` dirs."""
    root = root.resolve()
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune ignored directories in place so os.walk does not descend into them.
        dirnames[:] = sorted(d for d in dirnames if d not in ignored and d != ".git")
        base = Path(dirpath)
        for name in filenames:
            rel = base.joinpath(name).relative_to(root).as_posix()
            # Apply the same any-segment predicate as git mode for parity.
            if _is_ignored_path(rel, ignored):
                continue
            files.append(rel)
    return sorted(set(files))


def list_files(
    root: str | os.PathLike[str],
    *,
    plain_dir: bool = False,
    ignored: AbstractSet[str] = DEFAULT_IGNORES,
) -> list[str]:
    """Return the repository's files as sorted, POSIX, root-relative paths.

    Args:
        root: Repository root directory.
        plain_dir: When ``True``, walk the filesystem and make **no** git
            calls whatsoever. When ``False`` (default), use ``git ls-files``.
        ignored: Directory names to exclude at any depth (see
            ``DEFAULT_IGNORES``). A path is dropped if any of its directory
            segments matches; a file merely named like an ignored directory is
            kept.

    Returns:
        Sorted list of file paths relative to ``root`` using ``/`` separators.
        The repo-root prefix is never included.

    Raises:
        GitInventoryError: In git mode (``plain_dir=False``) when
            ``git ls-files`` exits non-zero (e.g. ``root`` is not a git repo).
    """
    root_path = Path(root)
    if plain_dir:
        return _list_plain(root_path, ignored)
    return _list_git(root_path, ignored)
