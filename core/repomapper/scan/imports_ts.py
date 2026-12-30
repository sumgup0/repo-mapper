"""TypeScript and JavaScript import edges and exported names: read each file,
extract, resolve, and state the gaps.

Joins the two halves that know nothing of each other: ``ts_accelerator.py``
(bytes to specifiers, needs tree-sitter) and ``ts_resolve.py`` (specifier to
target, standard library only). Without an accelerator no edge is produced and
one warning says why, so a missing edge is never mistaken for a missing import.

Requirement numbers refer to
https://github.com/sumgup0/repo-mapper/blob/v1.0.3/docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md
"""

from __future__ import annotations

import json
import posixpath
from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple

from .fsutil import MAX_EDGES_PER_FILE, MAX_READ_BYTES, StrPath, edges_left_out_warning, read_capped
from .languages import detect_language
from .npm import read_package_json
from .ts_accelerator import ExtractionFailed, TsAccelerator
from .ts_resolve import (
    PackageSummary,
    build_context,
    governing_config,
    resolve_specifier,
    script_context,
    summarize_package,
)
from .tsconfig import load_alias_tables
from .warning import ScanWarning

# The languages read here, in the order they are parsed. They share the limits of
# one parser, so a repository's bundled JavaScript cannot use them up before its
# TypeScript is read.
LANGUAGES = ("typescript", "javascript")

_COMPONENT_SUFFIXES = (".svelte", ".vue", ".astro")
_COMPONENT_WARNING = "imports inside single-file components (.svelte, .vue, .astro) not extracted"

# Exported names (schema 1.3) are never pruned, so they are capped instead. In a
# workspace with 619 TypeScript files (measured 2026-12-18) the most one file
# exported was 49, and the whole workspace 1,432 unique names at about 5 tokens
# each, so 5,000 such names add about 25k tokens. Names may be 200 characters
# long, so a count alone would let a repository built to inflate the map reach
# about 250k; the character limit (owner ruling 2026-12-18) keeps it near 30k.
# It counts a name as the map writes it: the map is ASCII JSON, so a letter
# outside ASCII takes 6 or 12 characters. Counting letters instead let such
# names reach about 290k (measured 2026-12-21).
MAX_EXPORTS_PER_FILE = 1000
MAX_EXPORTS_PER_SCAN = 5000
MAX_EXPORT_CHARACTERS_PER_SCAN = 100_000
_UNNAMED = "without a recorded name (destructuring, export =, export import, or not a plain identifier)"

# Dependency names kept from package.json files. Real manifests declare a few
# hundred. The last counts over the whole scan, because identical copies of a
# large manifest cost nothing in git. A manifest past either is not used, as one
# over the read limit is not.
_MAX_DECLARED_NAMES = 5000
_MAX_DECLARED_NAMES_PER_SCAN = 200_000


class TsScan(NamedTuple):
    """What the TypeScript and JavaScript files of a scan give the map."""

    edges: list[dict[str, Any]]
    warnings: list[ScanWarning]
    exports: list[str]


def extract_ts_edges(
    root: StrPath, files: list[str], accelerator: TsAccelerator | None, unavailable: str
) -> tuple[list[dict[str, Any]], list[ScanWarning]]:
    """Return ``(edges, warnings)`` for every scanned file of ``LANGUAGES``.
    See ``scan_typescript``, which also returns the exported names."""
    scan = scan_typescript(root, files, accelerator, unavailable)
    return scan.edges, scan.warnings


def scan_typescript(root: StrPath, files: list[str], accelerator: TsAccelerator | None, unavailable: str) -> TsScan:
    """Return the edges, warnings and exported names of every scanned file
    of ``LANGUAGES``. JavaScript is parsed as TSX, which reads JSX and CommonJS
    too; Flow types are parse errors.

    Args:
        root: Repository root.
        files: The scanned file list.
        accelerator: From ``detect_ts_accelerator``, or ``None``.
        unavailable: Why there is no accelerator. Used only in the warning.

    Edges have the same shape as Python ones, one per import statement (R8), and
    are sorted by ``(from_path, raw_specifier)``. A file keeps at most
    ``MAX_EDGES_PER_FILE`` of them; a warning counts the rest.

    Exported names come from the same parse and follow the same rules: none
    without the accelerator, none after a file's first parse error, and the
    existing warnings for both say so. They are one sorted list of unique names,
    at most ``MAX_EXPORTS_PER_FILE`` from a file, ``MAX_EXPORTS_PER_SCAN`` in all
    and ``MAX_EXPORT_CHARACTERS_PER_SCAN`` characters in all, with a warning
    counting what each limit left out.
    """
    root_path = Path(root)
    lowered = [path.lower() for path in files]
    warnings = [ScanWarning(_COMPONENT_WARNING)] if any(path.endswith(_COMPONENT_SUFFIXES) for path in lowered) else []
    if any(path.endswith((".mts", ".cts")) for path in lowered):
        warnings.append(ScanWarning("imports in .mts and .cts files not extracted"))
    by_language = {language: [path for path in files if detect_language(path) == language] for language in LANGUAGES}
    sources = [(path, language) for language, paths in by_language.items() for path in paths]
    languages = " and ".join(language for language, paths in by_language.items() if paths)
    if not sources:
        return TsScan([], warnings, [])
    if accelerator is None:
        unextracted = ScanWarning(f"{languages} imports not extracted (tree-sitter accelerator {unavailable})")
        return TsScan([], [unextracted, *warnings], [])

    packages, package_warnings = _read_packages(root_path, files)
    warnings.extend(package_warnings)
    aliases, alias_warnings = load_alias_tables(root_path, files)
    warnings.extend(alias_warnings)
    context = build_context(files, packages, aliases)
    contexts = {"typescript": context, "javascript": script_context(context)}
    for directory, table in sorted(context.packages.items()):
        if table is not None and table.oversized:
            manifest = posixpath.join(directory, "package.json")
            warnings.append(
                ScanWarning("imports field too large to follow; its # imports are left unresolved", manifest)
            )

    edges: list[dict[str, Any]] = []
    exports: set[str] = set()
    incomplete_configs: set[str] = set()
    reasons: Counter[str] = Counter()
    for path, language in sources:
        source = read_capped(root_path / path, MAX_READ_BYTES)
        if source is None:
            warnings.append(ScanWarning(f"could not be read, {language} imports not extracted", path))
            continue
        try:
            found = accelerator.extract(
                source[:MAX_READ_BYTES], language == "javascript" or path.lower().endswith(".tsx")
            )
        except ExtractionFailed as failure:
            warnings.append(ScanWarning(f"{failure}, imports not extracted", path))
            continue
        if found.has_errors or len(source) > MAX_READ_BYTES:
            warnings.append(ScanWarning(f"{language} parse errors, imports after the first one were left out", path))
        if found.left_out:
            warnings.append(
                ScanWarning(
                    f"{language} import(s) left out because the specifier is not a plain path or name",
                    path,
                    count=found.left_out,
                )
            )
        if found.exports_left_out:
            warnings.append(ScanWarning(f"{language} export(s) {_UNNAMED}", path, count=found.exports_left_out))
        # Unique first: each signature of an overloaded function repeats its name.
        names_of_file = list(dict.fromkeys(found.exports))
        if len(names_of_file) > MAX_EXPORTS_PER_FILE:
            left_out = len(names_of_file) - MAX_EXPORTS_PER_FILE
            warnings.append(
                ScanWarning(
                    f"{language} exported name(s) left out, over the limit of {MAX_EXPORTS_PER_FILE} per file",
                    path,
                    count=left_out,
                )
            )
        exports.update(names_of_file[:MAX_EXPORTS_PER_FILE])
        if len(found.specifiers) > MAX_EDGES_PER_FILE:
            warnings.append(edges_left_out_warning(path, len(found.specifiers) - MAX_EDGES_PER_FILE))
        for specifier in found.specifiers[:MAX_EDGES_PER_FILE]:
            target = resolve_specifier(path, specifier, contexts[language])
            reasons[target.reason] += 1
            if target.reason == "alias":
                config = governing_config(path, context)
                if config is not None and aliases[config].incomplete:
                    incomplete_configs.add(posixpath.join(config, "tsconfig.json"))
            edges.append(
                {
                    "from_path": path,
                    "to_path": target.to_path,
                    "raw_specifier": specifier,
                    "lang": language,
                    "resolution": target.resolution,
                    "confidence": target.confidence,
                }
            )

    warnings.extend(
        ScanWarning("extends a config that was not followed, so path aliases may be missing", config)
        for config in sorted(incomplete_configs)
    )
    if reasons["workspace"] or reasons["alias"]:
        warnings.append(
            ScanWarning(
                f"{languages} imports left unresolved: {reasons['workspace']} naming a package "
                f"of this repository, {reasons['alias']} using a path or build-tool alias"
            )
        )
    edges.sort(key=lambda edge: (edge["from_path"], edge["raw_specifier"]))
    names, limit_warnings = _limit_exports(sorted(exports), languages)
    return TsScan(edges, [*warnings, *limit_warnings], names)


def _read_packages(root: Path, files: list[str]) -> tuple[dict[str, PackageSummary | None], list[ScanWarning]]:
    """Summarize every scanned ``package.json`` by directory, ``None`` for one that
    could not be read or declares too many dependency names."""
    packages: dict[str, PackageSummary | None] = {}
    warnings: list[ScanWarning] = []
    names_kept = over_scan = 0
    for path in files:
        if posixpath.basename(path) != "package.json":
            continue
        # Summarized one at a time, so at most one parsed manifest is held at once.
        summary = summarize_package(read_package_json(root, path))
        size = 0 if summary is None else len(summary.declared)
        if size > _MAX_DECLARED_NAMES:
            warnings.append(
                ScanWarning(f"more than {_MAX_DECLARED_NAMES} dependency names, not used to resolve imports", path)
            )
            summary = None
        elif names_kept + size > _MAX_DECLARED_NAMES_PER_SCAN:
            over_scan += 1
            summary = None
        else:
            names_kept += size
        packages[posixpath.dirname(path)] = summary
    if over_scan:
        warnings.append(
            ScanWarning(
                "package.json file(s) not used to resolve imports, "
                f"over the limit of {_MAX_DECLARED_NAMES_PER_SCAN} dependency names per scan",
                count=over_scan,
            )
        )
    return packages, warnings


def _limit_exports(names: list[str], languages: str) -> tuple[list[str], list[ScanWarning]]:
    """Keep the first names of a sorted list within the per-scan limits. Cut
    alphabetically, so which names stay does not depend on file order."""
    warnings: list[ScanWarning] = []
    if len(names) > MAX_EXPORTS_PER_SCAN:
        warnings.append(
            ScanWarning(
                f"{languages} exported name(s) left out, over the limit of {MAX_EXPORTS_PER_SCAN} per scan",
                count=len(names) - MAX_EXPORTS_PER_SCAN,
            )
        )
        names = names[:MAX_EXPORTS_PER_SCAN]
    total = kept = 0
    for name in names:
        total += len(json.dumps(name)) - 2  # as the map writes it, without the quotes
        if total > MAX_EXPORT_CHARACTERS_PER_SCAN:
            break
        kept += 1
    if kept < len(names):
        warnings.append(
            ScanWarning(
                f"{languages} exported name(s) left out, "
                f"over the limit of {MAX_EXPORT_CHARACTERS_PER_SCAN} characters per scan",
                count=len(names) - kept,
            )
        )
    return names[:kept], warnings
