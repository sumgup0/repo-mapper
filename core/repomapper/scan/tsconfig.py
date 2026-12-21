"""Read path aliases from the ``tsconfig.json`` files of a scanned repository.

The one place that knows the format. It opens only scanned files and runs
nothing; ``ts_resolve.py`` matches imports against what it returns.

Requirement numbers (R15, ...) refer to
``docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md``.
"""

from __future__ import annotations

import re
from typing import Any

from .npm import load_json

# A whole string, kept as it is, or the thing to remove. Strings come first
# because "@/*", the alias this module exists to read, holds a comment opener.
# An unclosed string or comment matches to the end, and strings never give back
# what they matched, so no input makes the search start over at every character.
_STRING = r'"(?:[^"\\]|\\.)*+(?:"|\\?\Z)'
_COMMENT_RE = re.compile(_STRING + r"|(?P<remove>//[^\n]*|/\*.*?(?:\*/|\Z))", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(_STRING + r"|(?P<remove>,)(?=\s*[}\]])", re.DOTALL)


def parse_jsonc(text: str) -> Any:
    """Parse JSON that may have comments and trailing commas, as TypeScript
    reads its configs. Raises only ``ValueError``, whatever is wrong."""
    text = _COMMENT_RE.sub(lambda match: " " if match["remove"] else match[0], text)
    return load_json(_TRAILING_COMMA_RE.sub(lambda match: "" if match["remove"] else match[0], text))
