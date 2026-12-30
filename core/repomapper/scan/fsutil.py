"""Shared filesystem helpers for content readers.

Central place for the guards every content reader in the scanner must respect:
a binary-file check and an upper bound on how many bytes we will ever read
from a single file. Keeping these here means the size cap and the definition
of "binary" stay consistent across language stats, stub scanning, secret
redaction, and any future reader.
"""

from __future__ import annotations

import os
from typing import Union

from .warning import ScanWarning

StrPath = Union[str, "os.PathLike[str]"]

# Upper bound on bytes read from any single file. Files larger than this are
# never read in full; content readers cap their reads at this size so a giant
# blob cannot blow up memory or dominate runtime.
MAX_READ_BYTES = 2 * 1024 * 1024  # 2 MB

# Upper bound on import edges kept from any single file, in any language.
# Measured 2026-12-17 over about 15,600 real files (the Python 3.14 standard
# library and two large site-packages trees, sympy, numpy and torch among them):
# the most any file produced was 1,283. A hostile file of 200,000 "import a"
# lines fits under MAX_READ_BYTES and gave 200,000 edges at about 280 bytes each.
MAX_EDGES_PER_FILE = 5000

# Number of leading bytes sampled when sniffing for binary content.
_BINARY_SNIFF_BYTES = 8 * 1024  # 8 KB

# Size of each read chunk when counting lines.
_CHUNK_BYTES = 64 * 1024  # 64 KB


def is_binary(path: StrPath) -> bool:
    """Return ``True`` if ``path`` looks like a binary file.

    Samples up to the first ``_BINARY_SNIFF_BYTES`` bytes and treats the file
    as binary if it contains a NUL (``\\x00``) byte. Unreadable paths (missing,
    permission denied, or a directory) are conservatively reported as binary so
    callers skip them rather than crashing.
    """
    try:
        with open(path, "rb") as handle:
            chunk = handle.read(_BINARY_SNIFF_BYTES)
    except OSError:
        return True
    return b"\x00" in chunk


def count_lines(path: StrPath) -> int:
    """Count newline (``\\n``) bytes in ``path``, reading at most ``MAX_READ_BYTES``.

    Reads the file in binary in bounded chunks so a file larger than the cap is
    never loaded in full. ``MAX_READ_BYTES`` is read at call time, so tests may
    monkeypatch it. Returns 0 for unreadable paths.
    """
    total = 0
    remaining = MAX_READ_BYTES
    try:
        with open(path, "rb") as handle:
            while remaining > 0:
                chunk = handle.read(min(_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                total += chunk.count(b"\n")
                remaining -= len(chunk)
    except OSError:
        return 0
    return total


def read_capped(path: StrPath, limit: int) -> bytes | None:
    """The first ``limit + 1`` bytes of a text file, or ``None`` if it is binary or cannot be read.

    The byte past the limit lets the caller tell a cut-off file
    (``len(raw) > limit``) from one that fits. ``limit`` is an argument so a
    module passes its own ``MAX_READ_BYTES``, which tests replace per module.
    """
    try:
        with open(path, "rb") as handle:
            raw = handle.read(max(limit + 1, _BINARY_SNIFF_BYTES))
    except OSError:
        return None
    # The test is_binary makes, on bytes already read: one open, not two.
    return None if b"\x00" in raw[:_BINARY_SNIFF_BYTES] else raw[: limit + 1]


def read_text(path: StrPath, limit: int) -> str | None:
    """The text of a text file's first ``limit`` bytes; a longer file is cut off there.

    For readers that look for something line by line, where the start of a
    huge file is still worth reading. ``None`` as for ``read_capped``.
    """
    raw = read_capped(path, limit)
    return None if raw is None else raw[:limit].decode("utf-8", "replace")


def read_whole_text(path: StrPath, limit: int) -> str | None:
    """The text of a text file of at most ``limit`` bytes; ``None`` for a longer one too.

    For files parsed as a whole: a cut-off manifest can still parse, and would
    then claim only what happened to fit.
    """
    raw = read_capped(path, limit)
    return None if raw is None or len(raw) > limit else raw.decode("utf-8", "replace")


def edges_left_out_warning(relpath: str, left_out: int) -> ScanWarning:
    """The warning for a file that had more import edges than ``MAX_EDGES_PER_FILE``."""
    return ScanWarning(f"imports left out, over the limit of {MAX_EDGES_PER_FILE} per file", relpath, count=left_out)
