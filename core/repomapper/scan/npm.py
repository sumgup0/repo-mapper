"""Read ``package.json`` files from a scanned repository.

The one place that parses them. A scanned repository is untrusted: nesting a few
thousand levels deep makes ``json`` raise ``RecursionError``, and a very long
integer raises a plain ``ValueError``, so both count as malformed here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .fsutil import MAX_READ_BYTES, is_binary


def load_json(text: str) -> Any:
    """Parse untrusted JSON, raising only ``ValueError`` whatever is wrong."""
    if len(text) > MAX_READ_BYTES:
        raise ValueError("larger than the read limit")
    try:
        return json.loads(text.removeprefix("\ufeff"))
    except RecursionError as exc:
        raise ValueError("nested too deep") from exc


def parse_package_json(text: str) -> dict[str, Any] | None:
    """Return the manifest, or ``None`` if it is malformed or not an object."""
    try:
        data = load_json(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def read_package_json(root: Path, relpath: str) -> dict[str, Any] | None:
    """Read and parse one scanned file. ``None`` also covers a file that is
    missing, binary or over the read limit."""
    path = root / relpath
    if is_binary(path):
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES + 1)
    except OSError:
        return None
    return parse_package_json(raw.decode("utf-8", "replace")) if len(raw) <= MAX_READ_BYTES else None
