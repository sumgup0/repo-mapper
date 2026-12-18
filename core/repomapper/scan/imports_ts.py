"""TypeScript import edges: read each file, extract, resolve, and state the gaps.

Joins the two halves that know nothing of each other: ``ts_accelerator.py``
(bytes to specifiers, needs tree-sitter) and ``ts_resolve.py`` (specifier to
target, standard library only). Without an accelerator no edge is produced and
one warning says why, so a missing edge is never mistaken for a missing import.

Requirement numbers refer to
``docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md``.
"""

from __future__ import annotations

import posixpath
from collections import Counter
from pathlib import Path
from typing import Any

from .fsutil import MAX_EDGES_PER_FILE, MAX_READ_BYTES, StrPath, edges_left_out_warning, is_binary
from .languages import detect_language
from .npm import read_package_json
from .ts_accelerator import ExtractionFailed, TsAccelerator
from .ts_resolve import build_context, resolve_specifier, summarize_package

_COMPONENT_SUFFIXES = (".svelte", ".vue", ".astro")
_COMPONENT_WARNING = "imports inside single-file components (.svelte, .vue, .astro) not extracted"


def extract_ts_edges(
    root: StrPath, files: list[str], accelerator: TsAccelerator | None, unavailable: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return ``(edges, warnings)`` for every scanned ``.ts`` and ``.tsx`` file.

    Args:
        root: Repository root.
        files: The scanned file list.
        accelerator: From ``detect_ts_accelerator``, or ``None``.
        unavailable: Why there is no accelerator. Used only in the warning.

    Edges have the same shape as Python ones, one per import statement (R8), and
    are sorted by ``(from_path, raw_specifier)``. A file keeps at most
    ``MAX_EDGES_PER_FILE`` of them; a warning counts the rest.
    """
    root_path = Path(root)
    lowered = [path.lower() for path in files]
    warnings = [_COMPONENT_WARNING] if any(path.endswith(_COMPONENT_SUFFIXES) for path in lowered) else []
    if any(path.endswith((".mts", ".cts")) for path in lowered):
        warnings.append("imports in .mts and .cts files not extracted")
    sources = [path for path in files if detect_language(path) == "typescript"]
    if not sources:
        return [], warnings
    if accelerator is None:
        return [], [f"typescript imports not extracted (tree-sitter accelerator {unavailable})", *warnings]

    manifests = [path for path in files if posixpath.basename(path) == "package.json"]
    # Summarized one at a time, so at most one parsed manifest is held at once.
    packages = {posixpath.dirname(path): summarize_package(read_package_json(root_path, path)) for path in manifests}
    context = build_context(files, packages)
    for directory, table in sorted(context.packages.items()):
        if table is not None and table.oversized:
            manifest = posixpath.join(directory, "package.json")
            warnings.append(f"{manifest}: imports field too large to follow; its # imports are left unresolved")

    edges: list[dict[str, Any]] = []
    reasons: Counter[str] = Counter()
    for path in sources:
        source = _read(root_path / path)
        if source is None:
            warnings.append(f"{path}: could not be read, typescript imports not extracted")
            continue
        try:
            found = accelerator.extract(source[:MAX_READ_BYTES], path.lower().endswith(".tsx"))
        except ExtractionFailed as failure:
            warnings.append(f"{path}: {failure}, imports not extracted")
            continue
        if found.has_errors or len(source) > MAX_READ_BYTES:
            warnings.append(f"{path}: typescript parse errors, imports after the first one were left out")
        if found.left_out:
            warnings.append(
                f"{path}: {found.left_out} typescript import(s) left out because the specifier "
                "is not a plain path or name"
            )
        if len(found.specifiers) > MAX_EDGES_PER_FILE:
            warnings.append(edges_left_out_warning(path, len(found.specifiers) - MAX_EDGES_PER_FILE))
        for specifier in found.specifiers[:MAX_EDGES_PER_FILE]:
            target = resolve_specifier(path, specifier, context)
            reasons[target.reason] += 1
            edges.append(
                {
                    "from_path": path,
                    "to_path": target.to_path,
                    "raw_specifier": specifier,
                    "lang": "typescript",
                    "resolution": target.resolution,
                    "confidence": target.confidence,
                }
            )

    if reasons["workspace"] or reasons["alias"]:
        warnings.append(
            f"typescript imports not resolved in this version: {reasons['workspace']} naming a package "
            f"of this repository, {reasons['alias']} using a build-tool alias"
        )
    edges.sort(key=lambda edge: (edge["from_path"], edge["raw_specifier"]))
    return edges, warnings


def _read(path: Path) -> bytes | None:
    """Read one byte past the limit, so the caller can tell a cut-off file."""
    if is_binary(path):
        return None
    try:
        with open(path, "rb") as handle:
            return handle.read(MAX_READ_BYTES + 1)
    except OSError:
        return None
