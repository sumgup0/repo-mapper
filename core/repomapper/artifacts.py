"""The one place a script writes an output file, and refuses to follow links.

The documented runs have the scanned, untrusted repository as the current
directory, so a link it commits at ``artifacts`` or below could send a write anywhere.
"""

from __future__ import annotations

import os
from pathlib import Path


class ArtifactError(Exception):
    """An output or input file of a run cannot be used; the message is for the user."""


def _is_link(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _components_to_check(path: Path) -> list[str]:
    """Absolute paths of the components a planted link could occupy, outermost first.

    Below the current directory every component is checked; above it, or for a
    path outside it, they are the user's own (often links, such as /tmp on macOS),
    so only the final file is checked.
    """
    target = os.path.abspath(path)
    cwd = os.path.abspath(os.getcwd())
    try:
        # normcase: commonpath matches case-insensitively on Windows but returns
        # the first path's spelling.
        inside = os.path.normcase(os.path.commonpath([target, cwd])) == os.path.normcase(cwd)
    except ValueError:  # different drives on Windows
        inside = False
    if not inside or os.path.normcase(target) == os.path.normcase(cwd):
        return [target]
    components = []
    current = cwd
    for part in Path(os.path.relpath(target, cwd)).parts:
        current = os.path.join(current, part)
        components.append(current)
    return components


def write_text_artifact(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` as UTF-8 with ``\\n`` newlines and one final newline."""
    for component in _components_to_check(path):
        if _is_link(component):
            raise ArtifactError(f"{component}: is a link; refusing to write through it")
    if not text.endswith("\n"):
        text += "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except OSError as exc:
        raise ArtifactError(f"could not write {path} ({exc})") from exc


def refuse_link(path: Path) -> None:
    """Raise when ``path`` itself is a link, so an input is never read through one."""
    if _is_link(str(path)):
        raise ArtifactError(f"{path}: is a link; refusing to read through it")
