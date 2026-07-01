"""Python import graph: module map + ``ast``-based edge extraction.

This is the anti-hallucination-critical scanner module (design doc §3 C4):
the only import edges ever reported as ``"resolved"`` are Python edges whose
target is a real ``.py`` file present in the scanned file list, derived via
``ast`` — never guessed, never regex-pattern-matched across languages.
Everything else (external/stdlib packages, unresolvable dynamic imports,
other languages entirely) is reported ``"external"`` or ``"unresolved"``.
Under-drawing is always preferred to asserting a false dependency.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Dict, List


def _dotted_module_name(relpath: str) -> str:
    """Derive the dotted module name for a ``.py`` path, package-aware.

    ``pkg/a.py`` -> ``"pkg.a"``. ``pkg/__init__.py`` -> ``"pkg"`` (the
    *package's* name, not the literal ``"pkg.__init__"``) since importing a
    package always means importing its ``__init__.py`` under the hood, and
    every other consumer of this map (edge resolution) needs to look packages
    up by their real import name.
    """
    parts = PurePosixPath(relpath).parts  # already POSIX per repo convention
    stem_parts = list(parts[:-1]) + [PurePosixPath(parts[-1]).stem]
    if stem_parts and stem_parts[-1] == "__init__":
        stem_parts = stem_parts[:-1]
    return ".".join(stem_parts)


def build_module_map(files: List[str]) -> Dict[str, str]:
    """Map dotted Python module names to their source file, over ``files``.

    Only ``.py`` paths in ``files`` are considered; every other extension is
    silently ignored (this map is Python-only by construction — see the
    module docstring). ``__init__.py`` files are keyed by their *package*
    name (e.g. ``pkg/sub/__init__.py`` -> ``"pkg.sub"``), not a literal
    ``"pkg.sub.__init__"`` key, since that package name is what other code
    actually writes in an ``import``/``from`` statement.

    The output is a plain ``dict`` built in a single pass over the input
    order, but the *mapping itself* — the set of key/value pairs — is
    identical regardless of input order, so repeated calls on the same file
    set are interchangeable for resolution purposes.
    """
    module_map: Dict[str, str] = {}
    for relpath in files:
        if not relpath.endswith(".py"):
            continue
        module_map[_dotted_module_name(relpath)] = relpath
    return module_map
