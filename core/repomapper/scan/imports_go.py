"""Go import edges: read each file, extract, resolve, and state the gaps.

Joins the two halves that know nothing of each other: ``go_header.py`` (bytes
to import paths) and ``go_resolve.py`` (import path to target, from prepared
data). This module is the only one of the three that opens files.

An edge leads from a Go file to the package directory it imports, and only
within the module that governs the file. Requirement numbers (G, AE) refer to
docs/brainstorms/2026-12-26-go-import-edges-requirements.md.
"""

from __future__ import annotations

import posixpath
from collections import Counter
from pathlib import Path
from typing import Any

from .fsutil import MAX_EDGES_PER_FILE, MAX_READ_BYTES, StrPath, edges_left_out_warning, read_capped
from .go_header import read_go_header
from .go_resolve import build_go_context, governing_module, resolve_go_import
from .gomod import GoMod, read_go_mod
from .languages import detect_language
from .warning import ScanWarning

# Require paths kept from go.mod files: the same limits, for the same reason, as
# imports_ts._MAX_DECLARED_NAMES and _MAX_DECLARED_NAMES_PER_SCAN for the names
# of package.json files. The second counts over the whole scan, because
# identical copies of a large go.mod cost nothing in git (G11).
_MAX_REQUIRES_PER_MOD = 5000
_MAX_REQUIRES_PER_SCAN = 200_000

_UNUSABLE = "module path could not be read; go imports under it are classified but not resolved"
_SHADOWED = "module path starts with a standard-library name; imports of its own packages are left unresolved"


def scan_go(root: StrPath, files: list[str]) -> tuple[list[dict[str, Any]], list[ScanWarning]]:
    """Return ``(edges, warnings)`` for every scanned Go file.

    Edges have the shape of the Python and TypeScript ones; a resolved one names
    the imported package directory, ``.`` for the scan root. A file keeps at
    most ``MAX_EDGES_PER_FILE`` edges, the first in source order, and a warning
    counts the rest. Edges are sorted by ``(from_path, raw_specifier)``.
    """
    sources = [path for path in files if detect_language(path) == "go"]
    if not sources:
        return [], []
    root_path = Path(root)
    modules, warnings = _read_modules(root_path, files)
    context = build_go_context(files, modules)

    edges: list[dict[str, Any]] = []
    reasons: Counter[str] = Counter()
    shadowed_mods: set[str] = set()
    without_module = 0
    for path in sources:
        governing = governing_module(path, context)
        if governing is None:
            # Counted whether or not the file imports anything: the warning is
            # about which files no module covers.
            without_module += 1
        source = read_capped(root_path / path, MAX_READ_BYTES)
        if source is None:
            warnings.append(ScanWarning("could not be read, go imports not extracted", path))
            continue
        header = read_go_header(source[:MAX_READ_BYTES])
        if not header.complete or len(source) > MAX_READ_BYTES:
            warnings.append(
                ScanWarning(
                    "go import section could not be read to its end, imports after that point were left out", path
                )
            )
        if header.left_out:
            warnings.append(
                ScanWarning(
                    "go import(s) left out because the specifier is not a plain path or name",
                    path,
                    count=header.left_out,
                )
            )
        if len(header.specifiers) > MAX_EDGES_PER_FILE:
            warnings.append(edges_left_out_warning(path, len(header.specifiers) - MAX_EDGES_PER_FILE))
        for specifier in header.specifiers[:MAX_EDGES_PER_FILE]:
            target = resolve_go_import(path, specifier, context)
            reasons[target.reason] += 1
            if target.reason == "shadowed" and governing is not None:
                shadowed_mods.add(posixpath.join(governing[0], "go.mod"))
            edges.append(
                {
                    "from_path": path,
                    "to_path": target.to_path,
                    "raw_specifier": specifier,
                    "lang": "go",
                    "resolution": target.resolution,
                    "confidence": target.confidence,
                }
            )

    warnings.extend(ScanWarning(_SHADOWED, mod) for mod in sorted(shadowed_mods))
    if reasons["other-module"]:
        warnings.append(
            ScanWarning(
                f"go imports left unresolved: {reasons['other-module']} naming another module of this repository"
            )
        )
    if without_module:
        warnings.append(
            ScanWarning(
                "go file(s) have no go.mod above them; their imports are classified but not resolved",
                count=without_module,
            )
        )
    edges.sort(key=lambda edge: (edge["from_path"], edge["raw_specifier"]))
    return edges, warnings


def _read_modules(root: Path, files: list[str]) -> tuple[dict[str, GoMod | None], list[ScanWarning]]:
    """Read every scanned ``go.mod`` by directory, ``None`` for one that is
    unusable: unreadable, without a module path, or past a requires limit (G9)."""
    modules: dict[str, GoMod | None] = {}
    warnings: list[ScanWarning] = []
    requires_kept = 0
    for path in files:
        if posixpath.basename(path) != "go.mod":
            continue
        mod = read_go_mod(root, path)
        size = 0 if mod is None else len(mod.requires)
        if (
            mod is None
            or mod.module is None
            or size > _MAX_REQUIRES_PER_MOD
            or requires_kept + size > _MAX_REQUIRES_PER_SCAN
        ):
            warnings.append(ScanWarning(_UNUSABLE, path))
            mod = None
        else:
            requires_kept += size
        modules[posixpath.dirname(path)] = mod
    return modules, warnings
