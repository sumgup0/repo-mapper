"""Read ``go.mod`` files from a scanned repository.

The one place that parses them: the manifest list takes the ``require`` paths
from here, and Go import resolution takes the module path and the same
``require`` paths. Only ``module`` and ``require`` are read. ``replace`` is
skipped until phase B (docs/brainstorms/2026-12-26-go-import-edges-requirements.md,
"Found while planning"), and ``exclude``, ``retract`` and the rest carry
nothing the map uses.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

from .fsutil import MAX_READ_BYTES, is_binary
from .plain_text import is_plain_specifier


class GoMod(NamedTuple):
    module: str | None  # the module path; None when absent or not a plain specifier
    requires: tuple[str, ...]  # module paths of every require directive, sorted, unique


# A directive that opens a block, such as "require (" or "replace(". Matched
# against one comment-stripped line, so it cannot run across the file.
_BLOCK_OPENER_RE = re.compile(r"^([A-Za-z]+)\s*\($")


def _unquote(field: str) -> str:
    # go.mod allows a path as an interpreted ("...") or raw (`...`) string.
    # Module paths hold no escapes, so one pair of quotes is stripped as is.
    if len(field) >= 2 and field[0] == field[-1] and field[0] in '"`':
        return field[1:-1]
    return field


def parse_go_mod(text: str) -> GoMod:
    """Return the module path and the ``require`` paths of one ``go.mod``."""
    # Read line by line, as the go.mod grammar is: a file can hold any number
    # of require blocks (go mod tidy writes direct and indirect ones apart),
    # and lines inside replace or exclude blocks also look like
    # "module version" but are not dependencies.
    module: str | None = None
    seen_module = False
    requires: set[str] = set()
    block: str | None = None
    for raw_line in text.removeprefix("\ufeff").splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        if block is not None:
            if line.startswith(")"):
                block = None
            elif block == "require":
                if len(fields) >= 2:
                    requires.add(_unquote(fields[0]))
            elif block == "module" and not seen_module:
                seen_module = True
                module = _unquote(fields[0])
            continue
        opener = _BLOCK_OPENER_RE.match(line)
        if opener:
            block = opener.group(1)
            continue
        if fields[0] == "require" and len(fields) >= 3:
            requires.add(_unquote(fields[1]))
        elif fields[0] == "module" and len(fields) >= 2 and not seen_module:
            seen_module = True
            module = _unquote(fields[1])
    # The module path is written into the map, so it must pass the same
    # predicate as any other string from a scanned repository.
    if module is not None and not is_plain_specifier(module):
        module = None
    return GoMod(module, tuple(sorted(requires)))


def read_go_mod(root: Path, relpath: str) -> GoMod | None:
    """Read and parse one scanned file. ``None`` covers a file that is
    missing, binary or over the read limit."""
    path = root / relpath
    if is_binary(path):
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES + 1)
    except OSError:
        return None
    return parse_go_mod(raw.decode("utf-8", "replace")) if len(raw) <= MAX_READ_BYTES else None
