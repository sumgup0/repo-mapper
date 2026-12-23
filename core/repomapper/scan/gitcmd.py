"""The one place the scanner runs git.

Every git call of the scanner goes through here, because the scanned
repository is untrusted: git is found through absolute PATH entries only,
never by a search of the current directory and never inside the scanned tree,
and it runs with the repository's program-running config switched off.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from .fsutil import StrPath

# Only the real executable: PATHEXT would also admit git.cmd / git.bat, which
# Windows runs through cmd.exe with its own parsing and lookup rules.
_GIT_NAME = "git.exe" if os.name == "nt" else "git"


class GitNotFoundError(RuntimeError):
    """No usable git executable on PATH."""


def find_git(root: StrPath) -> str:
    """Absolute path of the git executable, from PATH entries only.

    Not ``shutil.which``: on Windows it searches the current directory first
    unless NoDefaultCurrentDirectoryInExePath is set, and the documented way
    to run a scan has the untrusted repository as the current directory.
    Relative and empty PATH entries also mean the current directory, so they
    are skipped. An absolute entry is the user's own setting and is honoured,
    except inside the scanned repository: a tool that puts one of its
    directories on PATH (``node_modules/.bin``, an activated environment) must
    not hand the scan a git that the repository supplied.
    """
    untrusted = _untrusted_directories(Path(root))
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        candidate = os.path.join(entry, _GIT_NAME)
        try:
            if not os.path.isfile(candidate):
                continue
            if os.name != "nt" and not os.access(candidate, os.X_OK):
                continue
            # The path as written, the path it resolves to, and the same
            # file name under every resolved folder above it: a link inside
            # the repository can point at a program outside it, a link
            # outside can lead in, and a path can do both, entering by a
            # link to any folder of the repository and leaving by another.
            written = Path(os.path.abspath(candidate))
            spellings = (
                written,
                Path(candidate).resolve(),
                *(parent.resolve() / _GIT_NAME for parent in written.parents),
            )
            if any(_passes_through(spelling, untrusted) for spelling in spellings):
                continue
        except OSError:
            continue
        return candidate
    raise GitNotFoundError("git was not found on PATH outside the scanned directory")


def _untrusted_directories(root: Path) -> list[os.stat_result]:
    """The scan root and the repository that holds it, as directory identities.

    Scanning a subdirectory does not make the rest of its repository trusted,
    so the nearest directory at or above the root with a ``.git`` entry counts
    too: that is the worktree git itself will treat as the repository. Only the
    nearest one, so a home directory that is also a repository does not put
    every git below it out of reach.
    """
    directories = [root]
    resolved = root.resolve()
    for directory in (resolved, *resolved.parents):
        if (directory / ".git").exists():
            directories.append(directory)
            break
    identities: list[os.stat_result] = []
    for directory in directories:
        try:
            identities.append(os.stat(directory))
        except OSError:
            continue
    return identities


def _passes_through(path: Path, untrusted: Sequence[os.stat_result]) -> bool:
    """Whether a directory above ``path`` is one of ``untrusted``.

    Directories are compared by identity, not by spelling: a case-insensitive
    file system, a link or a second mount gives one directory several names.
    """
    return any(os.path.samestat(os.stat(parent), known) for parent in path.parents for known in untrusted)


def run_git(
    root: StrPath,
    args: Sequence[str],
    *,
    in_repo: bool = True,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run git with ``args``, against ``root`` unless ``in_repo`` is False.

    Raises GitNotFoundError, OSError and subprocess.TimeoutExpired unchanged.
    """
    git = find_git(root)
    if not in_repo:
        return subprocess.run([git, *args], capture_output=True, timeout=timeout)
    # Repository-local config can name a program for git to run: ls-files reads the
    # index and git 2.53 was observed running the core.fsmonitor command (2026-12-22).
    # The same config can make git fetch a missing object by itself, and a fetch
    # runs the programs configured for its transport, so fetching is switched off
    # and no transport is allowed ("none" names no protocol).
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}
    argv = [git, "-c", "core.fsmonitor=false", "-C", str(root), *args]
    return subprocess.run(argv, capture_output=True, timeout=timeout, env=env)
