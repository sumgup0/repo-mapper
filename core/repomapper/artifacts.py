"""The one place a script writes an output file, and refuses to follow links.

The documented runs have the scanned, untrusted repository as the current
directory, so a link it commits at ``artifacts`` or below could send a write anywhere.
"""

from __future__ import annotations

import os
from pathlib import Path


class ArtifactError(Exception):
    """An output or input file of a run cannot be used; the message is for the user."""


def _is_link(path: Path) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _checked(path: Path, verb: str) -> Path:
    """The absolute form of ``path``, after refusing a link a repository could plant.

    Below the current directory every part of the path is checked; above it, or
    for a path outside it, the folders are the user's own (often links, such as
    /tmp on macOS), so only the file itself is. The current directory is found
    among the path's folders by identity, not by spelling, because a link or
    another letter case gives one directory several names. The caller must use
    the returned path: ``..`` is resolved in it as text, while the system would
    resolve it through a link.
    """
    target = Path(os.path.abspath(path))
    components = [target]
    # Outermost first: a link below the current directory that leads back to it
    # is the same directory too, and must not be taken for the starting point.
    for parent in reversed(target.parents):
        try:
            if os.path.samefile(parent, os.getcwd()):
                below = target.relative_to(parent).parts
                components = [parent.joinpath(*below[: count + 1]) for count in range(len(below))]
                break
        except OSError:  # a folder that does not exist yet
            continue
    for component in components:
        if _is_link(component):
            raise ArtifactError(f"{component}: is a link; refusing to {verb} through it")
    return target


def write_text_artifact(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` as UTF-8 with ``\\n`` newlines and one final newline."""
    target = _checked(path, "write")
    if not text.endswith("\n"):
        text += "\n"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except OSError as exc:
        raise ArtifactError(f"could not write {path} ({exc})") from exc


def refuse_link(path: Path) -> Path:
    """The path to read ``path`` from, after refusing to read through a planted link."""
    return _checked(path, "read")
