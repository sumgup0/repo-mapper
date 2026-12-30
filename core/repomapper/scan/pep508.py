"""The bare package name of a PEP 508 dependency string.

Shared by requirements.txt parsing (manifests.py) and pyproject.toml parsing (toml_manifests.py).
"""

from __future__ import annotations

import re

# Strips version specifiers/extras/environment markers from a PEP 508 -style
# dependency entry, e.g. "flask[async]==2.0.1; python_version>='3.8'" ->
# "flask". Shared by requirements.txt (pip) and PEP 621 `dependencies = [...]`
# arrays in pyproject.toml (toml_manifests.py), since both use the same
# name+specifier grammar for a single dependency string.
_PEP508_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def strip_dependency_name(entry: str) -> str:
    """Extract the bare package/module name from a PEP 508-style entry.

    Handles version specifiers, extras, and environment markers, e.g.
    ``"flask[async]==2.0.1; python_version>='3.8'"`` -> ``"flask"``. Shared
    by requirements.txt parsing in ``manifests.py`` and PEP 621 dependency-array parsing in
    ``toml_manifests.py`` so both use one definition of "bare dependency
    name" rather than two subtly different regexes.
    """
    match = _PEP508_NAME_RE.match(entry)
    return match.group(1) if match else ""
