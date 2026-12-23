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
    except inside the scan root: a tool that puts a directory of the scanned
    repository on PATH (``node_modules/.bin``, an activated environment) must
    not hand the scan a git that the repository supplied.
    """
    # A candidate is refused when its path touches the scan root at any step,
    # because links hide that in three ways: a link inside the root that points
    # at a program outside it resolves to an outside path, a link outside that
    # points in is written as an outside path, and a path can enter the root
    # through one link and leave it through another that the repository owns.
    # So the path as written, its resolved form and every resolved ancestor are
    # compared with both spellings of the root.
    scan_roots = (Path(root).resolve(), Path(os.path.abspath(root)))
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        candidate = os.path.join(entry, _GIT_NAME)
        try:
            if not os.path.isfile(candidate):
                continue
            if os.name != "nt" and not os.access(candidate, os.X_OK):
                continue
            written = Path(os.path.abspath(candidate))
            locations = (written, Path(candidate).resolve(), *(parent.resolve() for parent in written.parents))
        except OSError:
            continue
        if any(location.is_relative_to(base) for location in locations for base in scan_roots):
            continue
        return candidate
    raise GitNotFoundError("git was not found on PATH outside the scanned directory")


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
    # Repository-local config can name a program for git to run: ls-files reads the
    # index and git 2.53 was observed running the core.fsmonitor command (2026-12-22).
    repo_options = ["-c", "core.fsmonitor=false", "-C", str(root)] if in_repo else []
    return subprocess.run([git, *repo_options, *args], capture_output=True, timeout=timeout)
