"""Repository file inventory.

Enumerates the files that make up a repository, either from git's index
(the tracked set) or by walking the filesystem when git is unavailable or
undesired. All results are POSIX-style paths relative to the repo root and
are returned sorted, so callers get a deterministic listing.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Set as AbstractSet
from pathlib import Path

from .gitcmd import GitNotFoundError, run_git
from .warning import ScanWarning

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


_DRIVE_PREFIX = re.compile(r"[A-Za-z]:")

REFUSED_WARNING = "{} path(s) left out of the scan: not a regular file inside the scanned directory"
NO_TRACKED_WARNING = (
    "git lists no tracked files in this directory; if it is not under version control yet, pass --plain-dir"
)


def _is_link_or_junction(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _is_safe_name(rel: str) -> bool:
    """A relative name with no way out of the root: a hand-made index can hold anything."""
    if not rel or rel.startswith("/") or _DRIVE_PREFIX.match(rel):
        return False
    return all(seg not in ("", ".", "..") for seg in rel.split("/"))


def _is_regular_or_missing(path: str) -> bool:
    """True for a regular file, and for a missing one (a tracked file deleted from the tree).

    Anything else would make a reader open a link target, block on a FIFO or
    device, or try to read a directory such as a submodule entry.
    """
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and not os.path.isjunction(path)


def _filter_contained(root: Path, names: list[str]) -> tuple[list[str], int]:
    """Keep the names that are regular files inside ``root``; count the rest.

    Containment is decided on the real path of each parent directory, so a
    folder link anywhere above a file is caught, and cached per directory so a
    large repository costs one realpath per directory, not per file.
    """
    root_real = os.path.normcase(os.path.realpath(root))
    contained: dict[str, bool] = {"": True}
    kept: list[str] = []
    refused = 0
    for rel in names:
        if not _is_safe_name(rel) or not _is_regular_or_missing(os.path.join(root, rel)):
            refused += 1
            continue
        parent = rel.rpartition("/")[0]
        if parent not in contained:
            contained[parent] = _is_inside(root_real, os.path.join(root, parent))
        if not contained[parent]:
            refused += 1
            continue
        kept.append(rel)
    return kept, refused


def _is_inside(root_real: str, directory: str) -> bool:
    try:
        real = os.path.normcase(os.path.realpath(directory))
        # commonpath compares whole segments; normcase makes it right on case-insensitive Windows.
        return os.path.commonpath([root_real, real]) == root_real
    except (OSError, ValueError):  # unresolvable, or on another drive
        return False


def _list_git(root: Path, ignored: AbstractSet[str]) -> tuple[list[str], bool]:
    """List tracked files via ``git ls-files -z``, dropping ignored dir segments.

    Uses ``-z`` (NUL-delimited) framing and byte output so filenames with
    spaces or non-ASCII characters round-trip exactly. The flag says whether
    git listed any name at all, before ignored directories were dropped.
    """
    try:
        proc: subprocess.CompletedProcess[bytes] = run_git(root, ["ls-files", "-z"])
    except (GitNotFoundError, OSError) as exc:
        raise GitUnavailableError(str(exc)) from exc
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip()
        raise GitInventoryError(message or "git ls-files failed")
    files: list[str] = []
    listed_any = False
    for raw in proc.stdout.split(b"\x00"):
        if not raw:
            continue  # drop the empty trailing chunk after the final NUL
        listed_any = True
        rel = raw.decode("utf-8", "surrogateescape")
        # A backslash separates folders only on Windows; on POSIX it is part of
        # the file name, and rewriting it would turn ..\\x into a parent path.
        if os.name == "nt":
            rel = rel.replace("\\", "/")
        if _is_ignored_path(rel, ignored):
            continue
        files.append(rel)
    return sorted(set(files)), listed_any


def _list_plain(root: Path, ignored: AbstractSet[str]) -> tuple[list[str], int]:
    """List files by walking the filesystem, skipping ignored and ``.git`` dirs.

    Also returns how many linked folders were not entered, so they are counted
    with the other paths left out.
    """
    root = root.resolve()
    files: list[str] = []
    linked_folders = 0
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune ignored directories in place so os.walk does not descend into them.
        # Links and junctions are pruned too: os.walk enters a Windows junction
        # even with followlinks=False, and its files would come from outside the root.
        wanted = sorted(d for d in dirnames if d not in ignored and d != ".git")
        dirnames[:] = [d for d in wanted if not _is_link_or_junction(os.path.join(dirpath, d))]
        linked_folders += len(wanted) - len(dirnames)
        base = Path(dirpath)
        for name in filenames:
            rel = base.joinpath(name).relative_to(root).as_posix()
            # Apply the same any-segment predicate as git mode for parity.
            if _is_ignored_path(rel, ignored):
                continue
            files.append(rel)
    return sorted(set(files)), linked_folders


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
    return list_files_checked(root, plain_dir=plain_dir, ignored=ignored)[0]


def list_files_checked(
    root: str | os.PathLike[str], *, plain_dir: bool = False, ignored: AbstractSet[str] = DEFAULT_IGNORES
) -> tuple[list[str], list[ScanWarning]]:
    """Like list_files, plus the warnings for what was left out.

    A name is left out when it could make a reader open something other than
    a regular file inside ``root``: a link, a directory, a FIFO or device, a
    file reached through a folder link or junction, or a name that is absolute
    or climbs with ``..``. The scanned repository is untrusted, and every
    content reader opens ``root / name``.
    """
    root_path = Path(root)
    listed_any = True
    linked_folders = 0
    if plain_dir:
        names, linked_folders = _list_plain(root_path, ignored)
    else:
        names, listed_any = _list_git(root_path, ignored)
    kept, refused = _filter_contained(root_path, names)
    refused += linked_folders
    warnings: list[ScanWarning] = []
    if refused:
        warnings.append(ScanWarning(REFUSED_WARNING.format(refused)))
    if not listed_any:
        warnings.append(ScanWarning(NO_TRACKED_WARNING))
    return kept, warnings
