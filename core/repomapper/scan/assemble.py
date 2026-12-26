"""Assemble the two-tier ``repo-map.json`` payload (detail + summary) from M1-M4.

This is the Milestone 5 orchestration layer (design doc §6): every prior
milestone module produces a locally-sensible but independently-shaped
result, and ``build_detail`` is where those shapes get reconciled into the
single flat "detail" structure the schema expects; ``summarize`` then
derives the compact "summary" tier from that detail dict, and
``estimate_tokens`` gives both tiers (and Task 23's truncation logic) a
cheap, deterministic size estimate. Two reconciliation jobs for the detail
tier are called out explicitly in the implementation plan's M5 integration
notes and are handled here, not upstream:

1. **Warnings-shape normalization.** ``manifests.py`` embeds a
   ``warnings: List[str]`` key *inside* each per-manifest result dict;
   ``entrypoints.py`` has no warnings channel at all; ``imports_py.py``'s
   ``extract_edges`` returns a call-scoped ``(edges, warnings)`` tuple
   covering the whole invocation. ``build_detail`` collects all of these
   into one flat, deduplicated, sorted top-level ``warnings: List[str]``.
   Each shape was locally sensible for its own module; this is where they
   converge, not a bug in any of the upstream modules.

2. **``config_files`` shape reconciliation.**
   ``secrets.scan_and_redact_repo_text`` returns
   ``config_files: Dict[str, List[str]]`` -- ``{relpath: [key_name, ...]}``,
   keyed by path and valued by the sensitive file's extracted key names.
   The schema (§6) wants ``config_files: List[{path, kind}]`` -- a list of
   objects where ``kind`` is a file-*type* classification (``"env"``,
   ``"pem"``, ...), not key names. These are two independent deltas
   (dict -> list, key-names -> kind), not a rename. Nothing upstream
   produces a ``kind`` string at all, so it is derived here from *which*
   sensitive-filename pattern matched (see ``_CONFIG_FILE_KIND_PATTERNS``).
   The original per-file key-name list is not dropped: since nothing in the
   schema forbids an additional field and the key names are useful context
   for a reader deciding whether a config file needs a closer look, each
   entry keeps them under an extra ``"keys"`` field:
   ``{"path": ..., "kind": ..., "keys": [...]}``. This is documented here
   as the explicit, one-time decision the integration note asked for.

A third, smaller judgment call this module makes: ``extract_edges(root,
files, module_map)`` requires a module map built immediately beforehand at
every real call site. ``build_detail`` keeps the two calls explicit
(``build_module_map`` then ``extract_edges``) rather than having
``extract_edges`` build its own map internally -- this matches the already-
tested public signature with no upstream changes needed, and the map is
independently useful here anyway (it feeds ``modules[]`` grouping).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Union

from .cargo import find_cargo_packages, read_manifests
from .entrypoints import find_entrypoints
from .fsutil import count_lines, is_binary
from .imports_go import scan_go
from .imports_py import build_module_map, extract_edges
from .imports_ts import scan_typescript
from .inventory import DEFAULT_IGNORES, list_files_checked
from .languages import detect_language, language_stats
from .manifests import find_manifests, parse_manifest
from .plain_text import is_plain_label
from .secrets import scan_and_redact_repo_text
from .stubs import find_stubs_with_warnings, stub_coverage_warnings
from .tests_layout import detect_test_layout, is_test_file
from .ts_accelerator import TsAccelerator

StrPath = Union[str, "os.PathLike[str]"]

# ``ignored_paths[]`` in the schema (§6) is *reported* data describing what
# was skipped, sourced directly from inventory.DEFAULT_IGNORES -- the same
# set inventory.list_files uses to filter, imported above rather than
# redefined here so the two can never drift apart.

# --- config_files kind classification ---------------------------------------
#
# secrets.py's own sensitive-filename patterns are private
# (_SENSITIVE_FILENAME_PATTERNS / _is_sensitive_filename): this module does
# not reach into those underscore-prefixed names, since scan_and_redact_repo_text
# already tells us definitively *which* paths were treated as sensitive (the
# keys of its returned config_files dict) -- what's missing is only the
# *kind* label for each, which nothing upstream computes at all (per
# integration note 3). This mapping mirrors secrets.py's own pattern set
# (order matters: first match wins, most specific first) purely for
# classification, not for deciding sensitivity -- that decision was already
# made upstream.
_CONFIG_FILE_KIND_PATTERNS: list[tuple] = [
    ("env", lambda name: name == ".env" or name.startswith(".env.")),
    ("pem", lambda name: name.lower().endswith(".pem")),
    ("ssh_key", lambda name: name == "id_rsa" or name.startswith("id_rsa.")),
    ("key", lambda name: name.lower().endswith(".key")),
    ("keystore", lambda name: name.lower().endswith(".keystore")),
    ("keystore", lambda name: name.lower().endswith(".p12")),
    ("keystore", lambda name: name.lower().endswith(".pfx")),
]


def _config_file_kind(relpath: str) -> str:
    """Classify a sensitive config file's *kind* from its filename.

    Mirrors the pattern set ``secrets.py`` uses to decide sensitivity in the
    first place (``.env``/``.env.*`` -> ``"env"``, ``*.pem`` -> ``"pem"``,
    ``id_rsa*`` -> ``"ssh_key"``, ``*.key`` -> ``"key"``,
    ``*.keystore``/``*.p12``/``*.pfx`` -> ``"keystore"``). Falls back to
    ``"unknown"`` for a path that reached here via ``config_files`` without
    matching any of these -- defensive only, since every key in
    ``scan_and_redact_repo_text``'s ``config_files`` result already passed
    ``secrets.py``'s own sensitivity check.
    """
    name = Path(relpath).name
    for kind, predicate in _CONFIG_FILE_KIND_PATTERNS:
        if predicate(name):
            return kind
    return "unknown"


def _reshape_config_files(config_files_by_path: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Reshape secrets.py's ``{path: [keys]}`` into the schema's ``[{path, kind, keys}]``.

    See the module docstring's integration-note-3 section for the full
    rationale, including why ``keys`` is kept as an additional field rather
    than dropped. Sorted by path for deterministic output. Key names are
    chosen by the scanned repository, so only plain labels are kept.
    """
    return [
        {"path": path, "kind": _config_file_kind(path), "keys": sorted(key for key in keys if is_plain_label(key))}
        for path, keys in sorted(config_files_by_path.items())
    ]


def _dedupe_sorted(items: list[str]) -> list[str]:
    return sorted(set(items))


# Per-file warnings shared by many files are shortened (2026-12-17): a broken or
# hostile repository can produce one per file, thousands in all. A message
# shared by at most _COLLAPSE_ABOVE files keeps a line per file, as before.
_COLLAPSE_ABOVE = 20
_COLLAPSE_EXAMPLES = 3
# The scanner's own messages contain at most one ": ", so a per-file warning's
# path is found within two lookups from the right. Searching further would cost
# time growing with the square of a hostile path's length: from the left, 10,000
# paths of 4 KB made of ": " took 8.9 seconds (2026-12-17).
_SPLIT_TRIES = 4
# A leading number longer than this is not read as a count: int() refuses more
# than 4300 digits, and no count the scanner writes comes near this many.
_COUNT_DIGITS = 18


def _split_path(warning: str, paths: set[str]) -> tuple[str, str] | None:
    """``(path, message)`` for the longest scanned path ``warning`` starts with.

    The path must be followed by ``": "``. It is looked up rather than cut at
    a ``": "``, because a scanned repository chooses its own file names, and
    the search runs from the right, because the message after the path is the
    scanner's own text. Gives up after ``_SPLIT_TRIES`` lookups.
    """
    end = len(warning)
    for _ in range(_SPLIT_TRIES):
        index = warning.rfind(": ", 0, end)
        if index == -1:
            return None
        if warning[:index] in paths:
            return warning[:index], warning[index + 2 :]
        end = index
    return None


def _collapse_repeated_warnings(warnings: list[str], files: list[str]) -> list[str]:
    """Shorten per-file warnings that more than ``_COLLAPSE_ABOVE`` files share.

    A per-file warning is ``"<scanned path>: <message>"``. Files are grouped by
    message, with a leading count (``"3 typescript import(s) left out ..."``)
    treated as variable. A group past the limit keeps the lines of its first
    ``_COLLAPSE_EXAMPLES`` paths in sorted order, and one line counts the rest:
    ``"<n> more files: <message>"``, its leading count, if any, being the sum
    over those files. Every other warning is kept as it is. Returns a sorted,
    deduplicated list.
    """
    paths = set(files)
    kept: list[str] = []
    groups: dict[tuple[bool, str], list[tuple[str, int, str]]] = {}
    for warning in warnings:
        split = _split_path(warning, paths)
        if split is None:
            kept.append(warning)
            continue
        path, message = split
        head, _, rest = message.partition(" ")
        counted = head.isascii() and head.isdigit() and len(head) <= _COUNT_DIGITS and bool(rest)
        key = (True, rest) if counted else (False, message)
        groups.setdefault(key, []).append((path, int(head) if counted else 0, warning))

    for (counted, text), members in groups.items():
        if len(members) <= _COLLAPSE_ABOVE:
            kept.extend(warning for _, _, warning in members)
            continue
        members.sort()
        shown, hidden = members[:_COLLAPSE_EXAMPLES], members[_COLLAPSE_EXAMPLES:]
        kept.extend(warning for _, _, warning in shown)
        message = f"{sum(count for _, count, _ in hidden)} {text}" if counted else text
        kept.append(f"{len(hidden)} more files: {message}")
    return _dedupe_sorted(kept)


def _collect_warnings(
    manifests: list[dict[str, Any]], edge_warnings: list[str], package_warnings: list[str], files: list[str]
) -> list[str]:
    """Fold every M1-M4 warnings shape into one flat, deduped, sorted list.

    Sources (see the module docstring's integration-note-1 section):

    - ``manifests[].warnings``: a ``List[str]`` embedded per-manifest by
      ``manifests.parse_manifest`` (present only on manifests that hit a
      degraded/fallback path; absent otherwise).
    - ``edge_warnings``: the whole-invocation ``List[str]`` returned
      alongside the edges of ``extract_edges``, ``scan_typescript`` and
      ``scan_go`` (syntax
      errors on individual files, the once-per-call cross-language scope note).
    - ``package_warnings``: the same shape from ``find_cargo_packages``, for
      dependencies that could not be confirmed as edges.
    - ``entrypoints.py`` has no warnings channel at all, so there is
      nothing to fold in from it -- not an omission, just nothing to collect.

    Identical strings across sources (or repeated within one) are
    deduplicated; the result is sorted for deterministic output. Per-file
    warnings that many of ``files`` share are shortened by
    ``_collapse_repeated_warnings``.
    """
    collected: list[str] = [*edge_warnings, *package_warnings]
    for manifest in manifests:
        collected.extend(manifest.get("warnings", []))
    return _collapse_repeated_warnings(_dedupe_sorted(collected), files)


def _module_name_for(relpath: str) -> str:
    """Group ``relpath`` into a top-level module/package bucket.

    Grouping granularity (documented judgment call, per Task 21's brief):
    a file's module is its **first path segment** (the top-level directory
    or package it lives directly under), e.g. ``pkg/sub/b.py`` and
    ``pkg/a.py`` both group under module ``"pkg"``; a file at the repo root
    with no directory segment (e.g. ``README.md``, top-level ``main.py``)
    groups under the synthetic module name ``"."`` (repo root).

    This is deliberately simpler than deriving Python package names from
    the import module map for ``.py`` files and falling back to directory
    grouping for everything else: a single, uniform rule that treats every
    language identically is easier to reason about for a first cut of
    "what are the top-level subsystems of this repo," and it still lines up
    with the Python module map for the common case of one top-level package
    per directory (``pkg/a.py`` groups under ``"pkg"`` either way). A
    finer-grained, language-aware grouping can be layered on later if the
    single-segment bucket proves too coarse for large monorepos.
    """
    parts = relpath.split("/")
    if len(parts) == 1:
        return "."  # repo-root file, no containing directory
    return parts[0]


def _build_modules(files: list[str]) -> list[dict[str, Any]]:
    """Group ``files`` into top-level module buckets (see ``_module_name_for``).

    Returns ``[{"name": module_name, "file_count": n}, ...]`` sorted by module
    name. The paths themselves are not repeated: ``files[]`` already lists
    every one, and a file's module is its first path segment. Until schema
    1.2 each bucket listed its paths, and on a 4,259-file monorepo that cost
    about 101k tokens in each tier, most of the default budget for the
    summary alone (trial, 2026-12-18).
    """
    counts: dict[str, int] = {}
    for relpath in files:
        name = _module_name_for(relpath)
        counts[name] = counts.get(name, 0) + 1
    return [{"name": name, "file_count": counts[name]} for name in sorted(counts)]


def _is_config_path(relpath: str, config_file_paths: Any) -> bool:
    """Return ``True`` if ``relpath`` should be flagged ``files[].is_config``.

    A file counts as config if it was already classified as a sensitive
    config file by the redaction pipeline (``config_files[]``, which is the
    authoritative "this is a secrets-bearing config file" signal already
    computed upstream) -- there is no separate, independent notion of
    "config" computed here; reusing that set avoids a second, possibly
    inconsistent definition of "config file" living in this module.
    """
    return relpath in config_file_paths


def build_detail(
    root: StrPath,
    ref: str,
    *,
    plain_dir: bool = False,
    ts_accelerator: TsAccelerator | None = None,
    ts_unavailable: str = "not requested",
) -> dict[str, Any]:
    """Assemble the full "detail" tier of ``repo-map.json`` for ``root`` at ``ref``.

    Orchestrates every M1-M4 scanner module in one deterministic pass:
    ``list_files`` -> ``language_stats`` -> ``find_manifests`` +
    ``parse_manifest`` per manifest -> ``find_entrypoints`` ->
    ``detect_test_layout`` -> ``build_module_map`` + ``extract_edges`` ->
    ``scan_typescript`` -> ``scan_go`` ->
    ``find_cargo_packages`` -> ``find_stubs`` ->
    ``scan_and_redact_repo_text``. See the module
    docstring for the two shape-reconciliation jobs this function performs
    (warnings folding, ``config_files`` reshaping) and ``_module_name_for``
    for the ``modules[]`` grouping rule.

    Args:
        root: Repository root to scan.
        ref: The git ref this scan represents. Not currently used to check
            out or diff anything (the scan always reads the working tree at
            ``root`` as it stands) -- accepted here so the detail dict's
            caller (the CLI, Task 24) has a single place to thread it
            through if a future revision needs it, and because ``ref``
            travels alongside ``root`` conceptually even though today's
            scan is ref-agnostic (it inspects whatever is on disk).
        plain_dir: Forwarded to ``inventory.list_files`` unchanged. When
            ``True``, the file inventory is built by walking the
            filesystem and makes **no** git calls at all (for a directory
            that either is not a git repository or should be scanned
            without relying on git); when ``False`` (default),
            ``list_files`` uses ``git ls-files`` and raises
            ``GitInventoryError`` if that fails. This is the one seam
            ``plain_dir`` needs to reach in this whole orchestration --
            every other M1-M4 call in this function takes the already-
            resolved ``files`` list and has no git-vs-filesystem
            distinction of its own.
        ts_accelerator: Extracts TypeScript and JavaScript imports, from
            ``detect_ts_accelerator``. Passed in rather than detected here, so
            that what is installed on a machine changes a map only when the
            caller asked for it and can record it in ``tool_versions``.
        ts_unavailable: Why ``ts_accelerator`` is ``None``, for the warning.

    Returns:
        A dict with every key the schema's detail tier requires: ``files``,
        ``languages``, ``entrypoints``, ``manifests``, ``config_files``,
        ``tests``, ``import_edges``, ``packages``, ``modules``, ``stubs``,
        ``secrets_redacted``, ``ignored_paths``, ``exports``, ``warnings``.
        Every list value is sorted for deterministic output.

    Raises:
        GitInventoryError: Propagated unchanged from ``list_files`` when
            ``plain_dir`` is ``False`` and ``root`` is not a git
            repository. This function does not catch it -- turning that
            into an actionable, non-crashing CLI message is Task 24's job
            (the CLI), not this orchestration function's.
    """
    del ref  # accepted for interface symmetry with the CLI; scan is ref-agnostic today

    root_path = Path(root)
    # GitInventoryError propagates (git mode only). The warnings say what was
    # left out as not being a regular file inside the root.
    files, inventory_warnings = list_files_checked(root_path, plain_dir=plain_dir)

    languages = language_stats(root_path, files)

    manifest_paths = find_manifests(files)
    manifests = [parse_manifest(root_path, path) for path in manifest_paths]

    entrypoints = find_entrypoints(root_path, files)
    entrypoint_paths = {e["path"] for e in entrypoints}

    tests = detect_test_layout(root_path, files, manifests)

    module_map = build_module_map(files)
    # ``manifests`` is passed as declared-dependency evidence: it lets an
    # edge that resolves to no scanned file be reported ``third_party``
    # (declared, ordinary) rather than ``unresolved`` (unaccounted for).
    # It is already parsed above, so this costs nothing extra.
    python_edges, edge_warnings = extract_edges(root_path, files, module_map, manifests)
    ts_edges, ts_warnings, exports = scan_typescript(root_path, files, ts_accelerator, ts_unavailable)
    go_edges, go_warnings = scan_go(root_path, files)
    import_edges = sorted(
        [*python_edges, *ts_edges, *go_edges], key=lambda edge: (edge["from_path"], edge["raw_specifier"])
    )

    packages, package_warnings = find_cargo_packages(read_manifests(root_path, files))

    stubs, stub_limit_warnings = find_stubs_with_warnings(root_path, files)
    stub_warnings = [*stub_limit_warnings, *stub_coverage_warnings(root_path, files)]

    redaction = scan_and_redact_repo_text(root_path, files)
    config_files = _reshape_config_files(redaction["config_files"])
    config_file_paths = {entry["path"] for entry in config_files}

    modules = _build_modules(files)

    file_records: list[dict[str, Any]] = []
    for relpath in files:
        abs_path = root_path / relpath
        try:
            size_bytes = abs_path.stat().st_size
        except OSError:
            size_bytes = 0
        # language_stats only returns aggregated per-language totals, not a
        # per-file breakdown, so per-file lang/loc are computed directly here
        # via the same classifier and fsutil guards every other reader in
        # the scanner uses (binary files contribute loc=0, matching
        # language_stats's own treatment of binaries).
        binary = is_binary(abs_path)
        file_records.append(
            {
                "path": relpath,
                "lang": detect_language(relpath),
                "size_bytes": size_bytes,
                "loc": 0 if binary else count_lines(abs_path),
                "is_test": is_test_file(relpath),
                "is_config": _is_config_path(relpath, config_file_paths),
                "is_entrypoint": relpath in entrypoint_paths,
            }
        )

    warnings = _collect_warnings(
        manifests,
        [*inventory_warnings, *edge_warnings, *ts_warnings, *go_warnings, *stub_warnings],
        package_warnings,
        files,
    )

    return {
        "files": sorted(file_records, key=lambda f: f["path"]),
        "languages": languages,
        "entrypoints": sorted(entrypoints, key=lambda e: e["path"]),
        "manifests": sorted(manifests, key=lambda m: m["path"]),
        "config_files": config_files,
        "tests": tests,
        "import_edges": import_edges,
        "packages": packages,
        "modules": modules,
        "stubs": sorted(stubs, key=lambda s: (s["path"], s["line"])),
        "secrets_redacted": redaction["secrets_redacted"],
        "ignored_paths": sorted(DEFAULT_IGNORES),
        "exports": exports,
        "warnings": warnings,
    }


# --- Summary tier + token estimator (Task 22) -------------------------------
#
# Placement note: both functions live in this module rather than a separate
# ``layering.py``. ``summarize`` is a pure, small transform of exactly the
# dict ``build_detail`` returns -- it has no independent state or scanning
# logic of its own, so splitting it into another file would mean two modules
# that must always change in lockstep (any new detail key a summary should
# reflect touches both), for no reuse benefit today. ``estimate_tokens`` is
# smaller still and used by both ``summarize``'s own size-comparison story
# and Task 23's truncation loop; keeping it next to ``summarize`` keeps the
# "compact tier" concerns (what goes in the summary, how big is either tier)
# together. If a future milestone grows enough independent layering logic
# (e.g. multiple summary variants, a caching layer) to justify a dedicated
# module, this can be split out then without churning ``build_detail`` itself.


def estimate_tokens(obj: Any) -> int:
    """Roughly estimate the token count of ``obj`` once JSON-serialized.

    Formula (documented per Task 22's brief): ``len(json.dumps(obj)) // 4``
    -- integer (floor) division, so a serialized size under 4 characters
    estimates to ``0`` tokens rather than rounding up. This is a coarse,
    deliberately cheap approximation (roughly "4 characters per token" is a
    commonly cited rule of thumb for English-ish/JSON-ish text with typical
    LLM tokenizers) -- not a call into any real tokenizer, since this
    estimate only needs to be good enough to drive a truncation *decision*
    (Task 23), not to be an exact token count. ``json.dumps`` is called with
    its default arguments (no ``indent``, default separators), matching how
    the estimate is used relative to ``summarize``'s own size comparison.
    """
    return len(json.dumps(obj)) // 4


def _edge_counts_by_resolution(import_edges: list[dict[str, Any]]) -> dict[str, int]:
    """Tally ``import_edges[]`` by ``resolution`` (resolved/unresolved/external).

    Lets an agent see the shape of the import graph (how much of it is
    solid vs. under-drawn, per design §3 C4) without loading the full
    ``import_edges[]`` detail list -- the entire point of a summary tier.
    """
    counts: dict[str, int] = {}
    for edge in import_edges:
        resolution = edge["resolution"]
        counts[resolution] = counts.get(resolution, 0) + 1
    return {resolution: counts[resolution] for resolution in sorted(counts)}


def _language_loc_summary(languages: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    """Pass through ``languages{}`` as-is for the summary tier.

    ``languages{}`` (from ``language_stats``) is already a compact
    per-language ``{files, loc}`` aggregate -- there is nothing further to
    compress here, so the summary carries the same dict rather than
    reconstructing an equivalent one. Kept as its own function (rather than
    inlined in ``summarize``) so each summary field has one clearly-named
    place to look, matching the rest of this module's style.
    """
    return languages


def summarize(detail: dict[str, Any]) -> dict[str, Any]:
    """Produce the compact "summary" tier of ``repo-map.json`` from ``detail``.

    Required fields (Task 22's brief: "module list, entrypoints,
    language/LOC counts, edge counts, stub count"):

    - ``modules``: the same ``modules[]`` grouping ``build_detail`` computed
      (module name + its file count) -- an agent can see the repo's
      top-level subsystems without loading ``files[]``.
    - ``entrypoints``: ``detail["entrypoints"]`` unchanged -- already compact
      (``{path, kind, evidence}`` per entry, no per-file minutiae to strip).
    - ``languages``: ``detail["languages"]`` unchanged -- already the
      per-language ``{files, loc}`` aggregate; nothing to compress further.
    - ``edge_counts``: ``import_edges[]`` tallied by ``resolution`` (see
      ``_edge_counts_by_resolution``) instead of the full edge list.
    - ``stub_count``: ``len(detail["stubs"])`` instead of the full stub list.

    This is intentionally *not* a byte-for-byte copy of any detail-tier
    list except ``entrypoints``/``modules``/``languages`` (already compact);
    ``import_edges[]`` and ``stubs[]`` are specifically the two detail lists
    this function collapses to counts, since those are the ones most likely
    to be large (one entry per import statement / per stub marker) relative
    to what a first-pass agent needs to know ("how big is the import graph,"
    "how many stubs exist") before deciding whether to drill into the full
    detail tier at all.

    The result is always meaningfully smaller, serialized, than ``detail``
    itself (verified by the test suite): the two fields most proportional
    to repo size (``import_edges[]``, ``stubs[]``) are reduced to
    fixed-size counts, and every other schema-detail field (``files[]``,
    ``manifests[]``, ``config_files[]``, ``tests``, ``secrets_redacted``,
    ``ignored_paths``, ``warnings``) is omitted entirely -- the summary
    tier's whole purpose is to be loadable without pulling in the rest.
    """
    return {
        "modules": detail["modules"],
        "entrypoints": detail["entrypoints"],
        "languages": _language_loc_summary(detail["languages"]),
        "edge_counts": _edge_counts_by_resolution(detail["import_edges"]),
        "stub_count": len(detail["stubs"]),
    }


# --- Deterministic truncation under a token ceiling (Task 23) ---------------
#
# Priority order (documented judgment call, per Task 23's brief): each step
# is tried in turn, and the loop stops as soon as the running estimate fits
# under ``max_tokens``. The first step is the loss that cannot be avoided:
# ``truncation_applied=True`` promises consumers that import_edges[] AND
# manifests[] are both collapsed (see ``validate.py``), so both collapse
# together before anything optional is dropped. They used to be separate,
# later steps; stopping before the last one then produced a map that failed
# its own validation (found 2026-12-17 on a 123k-token map at the default
# ceiling). The remaining steps go least-informative-loss first. A
# transform that finds nothing to prune (e.g. no import edges) leaves no
# note, so ``pruning_notes`` never names an array that was empty all along.
# This is a fixed,
# hard-coded sequence rather than a size-proportional/adaptive one, since
# the task calls for "deterministic": the same detail + the same
# max_tokens must always drop exactly the same things, and a fixed
# checklist evaluated in order guarantees that trivially (no floating-point
# ratios, no randomness, no order-dependent set/dict iteration anywhere in
# the steps themselves -- every collection built below is either already
# sorted or built from an already-sorted input).
#
#   1. Collapse both arrays whose shape ``truncation_applied`` governs:
#      - ``import_edges[]`` into per-module edge counts
#        (``[{"from_module", "to_module", "count"}]``, using the same
#        ``_module_name_for`` grouping as ``modules[]``) instead of one
#        entry per raw import statement. This loses per-symbol resolution
#        detail but keeps the *shape* of the dependency graph between
#        top-level modules, which is usually what matters once the map is
#        too large to read edge-by-edge anyway.
#      - ``manifests[]`` declared-dependency detail down to just
#        ``{path, ecosystem}`` per manifest (dependency *lists* can be
#        long; the manifest's existence and ecosystem are the structurally
#        important part once budget is tight).
#   2. Drop ``loc``/``size_bytes`` from every ``files[]`` entry. This is
#      the most granular, least structurally significant data in the
#      detail tier -- a reader can still see every file's path/lang/
#      is_test/is_config/is_entrypoint flags, just not its exact size, so
#      this step never removes a *file* from view, only two numeric
#      fields per file.
#   3. Drop ``stubs[]`` entirely (down to nothing -- ``summary.stub_count``
#      already carries the aggregate count, so this is not a total loss of
#      information, just of per-stub location detail).
#
# ``packages[]`` is deliberately not in the list: once manifests[] is collapsed
# it is the only dependency evidence left. It grows with the number of
# dependencies between packages, at roughly 14 tokens each (measured
# 2026-12-17), so a workspace with thousands of them can exceed the ceiling
# with everything else already pruned.
#
# ``exports[]`` (schema 1.3) is not in the list either: the owner ruled on
# 2026-12-18 that it is never pruned. It is capped where it is built instead
# (``imports_ts.MAX_EXPORTS_PER_SCAN`` names and
# ``imports_ts.MAX_EXPORT_CHARACTERS_PER_SCAN`` characters), about 30k tokens.
#
# ``summary`` is never touched by any step -- it is not even passed through
# the priority loop, only used (read-only) to compute the running token
# estimate for the combined payload each step is being measured against.


def _prune_file_minutiae(detail: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``detail`` with ``loc``/``size_bytes`` dropped from ``files[]``."""
    pruned = dict(detail)
    pruned["files"] = [
        {k: v for k, v in record.items() if k not in ("loc", "size_bytes")} for record in detail["files"]
    ]
    return pruned


def _collapse_edges_to_module_counts(detail: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``detail`` with ``import_edges[]`` collapsed to per-module counts.

    Each edge's ``from_path``/``to_path`` is mapped to its top-level module
    via ``_module_name_for`` (the same grouping ``modules[]`` uses), so the
    collapsed edges describe module-to-module dependency counts rather than
    file-to-file/symbol-to-symbol detail. An edge with ``to_path is None``
    (unresolved/external) has no target module to report, so it is grouped
    under the synthetic target module ``"(external)"`` -- still counted,
    never silently dropped.
    """
    counts: dict[tuple, int] = {}
    for edge in detail["import_edges"]:
        from_module = _module_name_for(edge["from_path"])
        if edge["to_path"] is None:
            to_module = "(external)"
        elif edge["lang"] == "go":
            # A Go to_path is a package directory, not a file (G22): "store" is
            # the module "store", where _module_name_for would read it as a file
            # at the root. The root package is ".", which this also keeps.
            to_module = edge["to_path"].split("/", 1)[0]
        else:
            to_module = _module_name_for(edge["to_path"])
        key = (from_module, to_module)
        counts[key] = counts.get(key, 0) + 1
    collapsed = [
        {"from_module": from_module, "to_module": to_module, "count": counts[(from_module, to_module)]}
        for from_module, to_module in sorted(counts)
    ]
    pruned = dict(detail)
    pruned["import_edges"] = collapsed
    return pruned


def _drop_stubs(detail: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``detail`` with ``stubs[]`` cleared (count survives in ``summary``)."""
    pruned = dict(detail)
    pruned["stubs"] = []
    return pruned


def _collapse_manifest_dependencies(detail: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``detail`` with each manifest reduced to ``{path, ecosystem}``."""
    pruned = dict(detail)
    pruned["manifests"] = [
        {"path": manifest["path"], "ecosystem": manifest["ecosystem"]} for manifest in detail["manifests"]
    ]
    return pruned


# Each step is a group of (note describing what it drops, the transform
# function) pairs. Steps run in this fixed order, and only while the previous
# state is still over budget. The budget is checked between steps, never inside
# one: the first step must leave a map that is valid with
# truncation_applied=True, because pruning may stop right after it.
_PRUNE_STEPS = [
    [
        ("collapsed import_edges[] to per-module edge counts", _collapse_edges_to_module_counts),
        ("collapsed manifests[] to path+ecosystem only", _collapse_manifest_dependencies),
    ],
    [("dropped files[].loc and files[].size_bytes", _prune_file_minutiae)],
    [("dropped stubs[] detail (count retained in summary.stub_count)", _drop_stubs)],
]


def prune(detail: dict[str, Any], summary: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any], bool, list[str]]:
    """Progressively strip ``detail``-tier fields until under ``max_tokens``.

    Tries each step in ``_PRUNE_STEPS`` (see the section comment above for
    the full priority order and rationale) in order, stopping as soon as
    the estimated combined size of ``summary`` plus the current (possibly
    already partially pruned) ``detail`` fits under ``max_tokens``, or once
    every step has been applied (nothing left to prune). ``summary`` is
    never mutated or pruned -- only read, to compute the running estimate
    the loop checks against.

    This is deterministic: the same ``detail``/``summary``/``max_tokens``
    always produces the same pruned result, since the steps run in a fixed
    order and each step's transform is itself deterministic (see the
    individual ``_prune_*``/``_collapse_*`` helpers).

    Note: the budget check below estimates ``{"summary": summary, "detail":
    current}``, but the CLI's actual written artifact wraps these under a
    flatter top-level envelope (``schema_version``, ``repo_root``,
    ``git_ref``, ``generated_at``, ``tool_versions``, ``truncation_applied``,
    ``pruning_notes``, plus ``summary``/``detail`` themselves -- see
    ``core/scripts/build_repo_map.py``). That envelope is a few hundred bytes
    at most, negligible against realistic ``max_tokens`` ceilings, so it does
    not change truncation *decisions* in practice -- but this estimate is not
    byte-exact against the final artifact on disk. Don't reverse-engineer
    this gap when tuning ``max_tokens`` near a hard boundary; the envelope is
    the reason for a small discrepancy, not a bug.

    Args:
        detail: The full detail-tier dict, as returned by ``build_detail``.
            Not the output of a prior ``prune`` call: the edge collapse
            needs full-shaped edges and raises ``KeyError`` on collapsed
            ones.
        summary: The summary-tier dict, as returned by ``summarize``. Read
            only, for sizing; never touched.
        max_tokens: The token ceiling to prune under, per
            ``estimate_tokens``.

    Returns:
        ``(pruned_detail, truncation_applied, pruning_notes)`` --
        ``pruned_detail`` is ``detail`` unchanged (the exact same object)
        when nothing needed pruning; ``truncation_applied`` is ``True`` iff
        at least one step ran; ``pruning_notes`` lists, in the order it
        happened, a human-readable description of everything that was
        actually dropped (``[]`` when nothing was pruned).
    """
    current = detail
    notes: list[str] = []

    if estimate_tokens({"summary": summary, "detail": current}) <= max_tokens:
        return current, False, []

    for step in _PRUNE_STEPS:
        for note, transform in step:
            pruned = transform(current)
            if pruned != current:
                notes.append(note)
            current = pruned
        if estimate_tokens({"summary": summary, "detail": current}) <= max_tokens:
            break

    return current, True, notes


def build_map(
    root: StrPath,
    ref: str,
    *,
    max_tokens: int,
    plain_dir: bool = False,
    ts_accelerator: TsAccelerator | None = None,
    ts_unavailable: str = "not requested",
) -> dict[str, Any]:
    """Build the full two-tier map (detail + summary), pruned under ``max_tokens``.

    This is the map-building entry point Task 23's brief refers to: it
    composes ``build_detail`` -> ``summarize`` -> ``prune`` into one call so
    truncation can be exercised end to end without the caller re-deriving
    that composition. The CLI (Task 24) builds on top of this same
    composition to add ref resolution, schema envelope fields
    (``schema_version``, ``generated_at``, ``tool_versions``, ...), and
    file writing.

    Args:
        root: Repository root to scan.
        ref: The git ref this scan represents (see ``build_detail``).
        max_tokens: Token ceiling passed to ``prune``.
        plain_dir: Forwarded unchanged to ``build_detail`` (and, in turn,
            ``inventory.list_files``) -- see ``build_detail``'s docstring.
        ts_accelerator: Forwarded unchanged to ``build_detail``.
        ts_unavailable: Forwarded unchanged to ``build_detail``.

    Returns a dict with ``detail`` (possibly pruned), ``summary`` (always
    intact -- ``prune`` never touches it), ``truncation_applied: bool``, and
    ``pruning_notes: List[str]``.

    Raises:
        GitInventoryError: Propagated unchanged from ``build_detail`` (and,
            in turn, ``list_files``) when ``plain_dir`` is ``False`` and
            ``root`` is not a git repository.
    """
    detail = build_detail(root, ref, plain_dir=plain_dir, ts_accelerator=ts_accelerator, ts_unavailable=ts_unavailable)
    summary = summarize(detail)
    pruned_detail, truncation_applied, pruning_notes = prune(detail, summary, max_tokens)
    return {
        "detail": pruned_detail,
        "summary": summary,
        "truncation_applied": truncation_applied,
        "pruning_notes": pruning_notes,
    }
