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

StrPath = Union[str, "os.PathLike[str]"]

# Upper bound on bytes read from any single file. Files larger than this are
# never read in full; content readers cap their reads at this size so a giant
# blob cannot blow up memory or dominate runtime.
MAX_READ_BYTES = 2 * 1024 * 1024  # 2 MB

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
