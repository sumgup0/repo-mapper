"""Resolve Go import paths, with the standard library only.

Where the import paths come from is not this module's concern (see
``go_header.py``). It decides where one leads from two things already in hand:
the scanned file list and the parsed ``go.mod`` files. It opens nothing, so an
import can never lead to something that was not scanned.

An import resolves only within the module that governs the importing file; a
package of any other module, even one in this repository, is reported and not
followed. The ordered rules of ``resolve_go_import`` are the "Resolution - phase
A" section of docs/brainstorms/2026-12-26-go-import-edges-requirements.md
(G and AE numbers below refer to it).
"""

from __future__ import annotations

import posixpath
from collections.abc import Mapping
from typing import Literal, NamedTuple

from .gomod import GoMod
from .languages import detect_language

# The top-level directories of src/ in Go 1.27.5, read 2026-12-26, less cmd,
# internal, vendor, builtin and testdata, which are not importable roots. To
# refresh: list the directories of src/ in the newest Go release and drop the
# same five. A standard library path never has a dot in its first element, but
# a module path may lack one too (AE8), so membership here is the test.
_STDLIB_NAMES = """
    archive arena bufio bytes cmp compress container context crypto database debug
    embed encoding errors expvar flag fmt go hash html image index io iter log maps
    math mime net os path plugin reflect regexp runtime simd slices sort strconv
    strings structs sync syscall testing text time unicode unique unsafe uuid weak
"""
GO_STDLIB_TOP_LEVEL: frozenset[str] = frozenset(_STDLIB_NAMES.split())

GoReason = Literal["cgo", "own", "own-missing", "shadowed", "other-module", "stdlib", "declared", "none"]


class GoTarget(NamedTuple):
    to_path: str | None
    resolution: str  # "resolved" | "unresolved" | "external" | "third_party"
    confidence: str  # "high" | "low"
    reason: GoReason


class GoContext(NamedTuple):
    # Directories that directly hold a non-test Go file: Go's package directories.
    package_dirs: frozenset[str]
    # Directory of each scanned go.mod to its GoMod, or None when unusable (G9).
    modules: Mapping[str, GoMod | None]
    # Module paths of the usable scanned go.mod files, for rule 5.
    module_paths: frozenset[str]
    # The requires of each usable go.mod, by directory, as sets for rule 6.
    requires: Mapping[str, frozenset[str]]


def build_go_context(files: list[str], modules: dict[str, GoMod | None]) -> GoContext:
    package_dirs = frozenset(
        posixpath.dirname(path) for path in files if detect_language(path) == "go" and not path.endswith("_test.go")
    )
    usable = {directory: mod for directory, mod in modules.items() if mod is not None and mod.module}
    # The repeated ``if mod.module`` below narrows the type for mypy only.
    return GoContext(
        package_dirs=package_dirs,
        modules=dict(modules),
        module_paths=frozenset(mod.module for mod in usable.values() if mod.module),
        requires={directory: frozenset(mod.requires) for directory, mod in usable.items()},
    )


def governing_module(from_path: str, context: GoContext) -> tuple[str, GoMod | None] | None:
    """The nearest scanned go.mod at or above ``from_path`` (G10).

    An unusable go.mod still ends the search: Go itself would stop there, so a
    file below it belongs to no module this scan can read (AE7).
    """
    directory = posixpath.dirname(from_path)
    while True:
        if directory in context.modules:
            return directory, context.modules[directory]
        if not directory:
            return None
        directory = posixpath.dirname(directory)


def _prefixes(specifier: str) -> list[str]:
    """Every leading run of whole elements of ``specifier``, longest first."""
    elements = specifier.split("/")
    return ["/".join(elements[:count]) for count in range(len(elements), 0, -1)]


def _resolve_own(elements: list[str], module_path: str, module_dir: str, context: GoContext) -> GoTarget:
    """Rule 3: the specifier names ``module_path`` or the path ``elements`` below it.

    Rule 2 has already refused an empty, ``.`` or ``..`` element, so the target
    directory cannot lie outside the module.
    """
    if module_path.split("/", 1)[0] in GO_STDLIB_TOP_LEVEL:
        # Go itself would take the standard library package, so the edge the
        # author meant cannot be told apart (AE8).
        return GoTarget(None, "unresolved", "low", "shadowed")
    target = posixpath.join(module_dir, *elements) if elements else module_dir
    directory = target
    while directory != module_dir:
        if directory in context.modules:
            # A nested go.mod makes the target part of another module (AE6).
            return GoTarget(None, "unresolved", "low", "other-module")
        directory = posixpath.dirname(directory)
    if target in context.package_dirs:
        return GoTarget(target or ".", "resolved", "high", "own")
    return GoTarget(None, "unresolved", "high", "own-missing")


def resolve_go_import(from_path: str, specifier: str, context: GoContext) -> GoTarget:
    """Where the import ``specifier`` written in ``from_path`` leads.

    The rules apply in order and the first that decides wins:

    1. ``C``: cgo.
    2. An empty, ``.`` or ``..`` element (a leading or trailing slash, ``//``,
       a relative path): unresolved. Go refuses such a path, so it is no import
       of the standard library or of a dependency, and a confident label on it
       would be wrong. This rule is checked ahead of the requirements' own
       order, which tested elements only below the module path.
    3. The governing module's own path or a path below it (``_resolve_own``).
    4. A standard library first element.
    5. A prefix that is the module path of another scanned go.mod.
    6. A prefix in the governing module's requires.
    7. Otherwise unresolved.

    Prefixes are looked up in sets, so the cost depends on the length of the
    specifier and not on the number of modules.
    """
    if specifier == "C":
        return GoTarget(None, "external", "high", "cgo")
    if any(element in ("", ".", "..") for element in specifier.split("/")):
        return GoTarget(None, "unresolved", "high", "none")
    governing = governing_module(from_path, context)
    module_dir, module = governing if governing is not None else ("", None)
    module_path = module.module if module is not None else None
    if module_path:
        if specifier == module_path:
            return _resolve_own([], module_path, module_dir, context)
        if specifier.startswith(module_path + "/"):
            return _resolve_own(specifier[len(module_path) + 1 :].split("/"), module_path, module_dir, context)
    if specifier.split("/", 1)[0] in GO_STDLIB_TOP_LEVEL:
        return GoTarget(None, "external", "high", "stdlib")
    if module_path:
        prefixes = _prefixes(specifier)
        if any(prefix in context.module_paths for prefix in prefixes):
            return GoTarget(None, "unresolved", "low", "other-module")
        requires = context.requires.get(module_dir, frozenset())
        if any(prefix in requires for prefix in prefixes):
            return GoTarget(None, "third_party", "high", "declared")
    return GoTarget(None, "unresolved", "high", "none")
