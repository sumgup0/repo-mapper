"""Stdlib-only structural validator for the assembled ``repo-map.json`` map.

This is the *actual* enforcement mechanism for the schema (design doc §6),
as opposed to ``core/schema/repo-map.schema.json`` -- a JSON Schema kept for
documentation/editor tooling only, which is necessarily more permissive on
one specific point this module handles correctly: draft-07 JSON Schema
cannot cleanly express "this array's item shape depends on a sibling field
elsewhere in the document," and the assembled map has exactly that
dependency (see below). ``validate()`` is hand-written, stdlib-only
(``isinstance``/key-presence checks; no ``jsonschema`` import, matching the
project's "runtime code is stdlib-only" convention even though this
particular check only ever runs at scan time, never at import time for a
downstream consumer).

Truncation-conditional item shapes (the one fact this module must respect;
see ``core/reference/repo-map-schema.md``): ``assemble.build_map``'s pruning logic
(Task 23) changes the ITEM SHAPE of two ``detail`` arrays, not just their
length, depending on ``truncation_applied``:

- ``detail.import_edges[]``: full per-edge ``{from_path, to_path,
  raw_specifier, lang, resolution, confidence}`` when
  ``truncation_applied`` is ``False``; collapsed ``{from_module, to_module,
  count}`` aggregates when ``True``.
- ``detail.manifests[]``: full ``{path, ecosystem, declared_dependencies,
  scripts}`` when ``False``; collapsed ``{path, ecosystem}`` when ``True``.

This was a deliberate, already-reviewed design decision (kept as-is:
aggregate counts assert nothing about which specific edges "mattered,"
which is more honest under the project's under-draw/anti-hallucination
principle than dropping specific edges outright would be) -- not something
to "fix" here. Every check against either array's item shape below
therefore branches on ``map["truncation_applied"]`` first; checking only
one shape unconditionally would falsely reject valid maps in the other
state.

Return-value contract: ``validate(map: Any) -> List[str]``. An empty list
means the map is structurally valid; a non-empty list is one human-readable
message per problem found (not just the first one -- see
``_validate_required_top_level_keys``, which checks every required key
rather than stopping at the first missing one, so a single call surfaces as
much of the problem as possible). This mirrors the existing
``(edges, warnings)``-style "flat list of strings" shape already used
elsewhere in the scanner (e.g. ``imports_py.extract_edges``'s second return
value) rather than introducing a new ``(bool, List[str])`` tuple: callers
that only care about validity can check ``bool(errors)``, and callers that
want the messages already have them.
"""

from __future__ import annotations

from typing import Any

from .cargo import is_package_name
from .ts_accelerator import is_plain_name

# --- Envelope shape -----------------------------------------------------
#
# Sourced from what core/scripts/build_repo_map.py's main() *actually*
# assembles as the top-level repo_map dict (not re-derived from the design
# doc's prose, per the task brief) -- see that module's `main()` for the
# literal dict construction this mirrors key-for-key.

_REQUIRED_TOP_LEVEL_TYPES: dict[str, type] = {
    "schema_version": str,
    "repo_root": str,
    "git_ref": str,
    "generated_at": str,
    "tool_versions": dict,
    "truncation_applied": bool,
    "pruning_notes": list,
    "summary": dict,
    "detail": dict,
}

# detail{}'s own sub-keys (build_detail's return value -- see assemble.py)
# and the container type each must be.
_DETAIL_LIST_KEYS = (
    "files",
    "entrypoints",
    "manifests",
    "config_files",
    "import_edges",
    "modules",
    "stubs",
    "ignored_paths",
    "warnings",
)
_DETAIL_DICT_KEYS = ("languages", "tests", "secrets_redacted")

# entrypoints[].kind: "build" was explicitly descoped from v1 (design doc
# §6 -- sketched originally, but no detector produces it and nothing
# downstream consumes it), so a stray "build" value is a real structural
# violation to catch, not a value to silently allow through. A tuple, so an
# unhashable junk value (a list or an object) compares unequal instead of raising.
_VALID_ENTRYPOINT_KINDS = ("cli", "server", "main")

# packages[].ecosystem and packages[].depends_on[].kind. Tuples, so an
# unhashable junk value compares unequal instead of raising.
_VALID_PACKAGE_ECOSYSTEMS = ("cargo",)
_VALID_DEPENDENCY_KINDS = ("normal", "build", "dev")

# Maps written before detail.packages existed. check_identifiers.py still
# accepts them, so the key is only required from 1.1 on.
_VERSIONS_WITHOUT_PACKAGES = ("1.0",)
# Likewise detail.exports, required from 1.3 on.
_VERSIONS_WITHOUT_EXPORTS = ("1.0", "1.1", "1.2")

# Full (untruncated) vs. collapsed (truncated) required-key sets for the two
# truncation-conditional arrays (see module docstring). These are the exact
# minimum required-field sets -- an item may carry additional fields (none
# of assemble.py's real shapes do here, but the check is deliberately
# "required fields present," not "exactly these fields and no others", for
# the same reasoning applied explicitly below to config_files[]).
_IMPORT_EDGE_FULL_KEYS = frozenset({"from_path", "to_path", "raw_specifier", "lang", "resolution", "confidence"})
_IMPORT_EDGE_COLLAPSED_KEYS = frozenset({"from_module", "to_module", "count"})
_MANIFEST_FULL_KEYS = frozenset({"path", "ecosystem", "declared_dependencies", "scripts"})
_MANIFEST_COLLAPSED_KEYS = frozenset({"path", "ecosystem"})


def _type_name(value: Any) -> str:
    return type(value).__name__


def _validate_required_top_level_keys(repo_map: dict[str, Any]) -> list[str]:
    """Check every required top-level key is present with the right type.

    Every required key is checked independently (not short-circuited at the
    first miss) so a single ``validate()`` call surfaces every problem at
    once -- useful both for a human reading CLI output and for the "each
    required key individually reported" test coverage.

    Note: ``bool`` is a subclass of ``int`` in Python, so an ``isinstance``
    check against ``bool`` alone would still (correctly) reject a plain
    ``int`` for ``truncation_applied`` -- ``isinstance(1, bool)`` is
    ``False`` -- there is no accidental over-acceptance here.
    """
    errors: list[str] = []
    for key, expected_type in _REQUIRED_TOP_LEVEL_TYPES.items():
        if key not in repo_map:
            errors.append(f"missing required top-level key: {key!r}")
            continue
        value = repo_map[key]
        if not isinstance(value, expected_type):
            errors.append(f"top-level key {key!r} must be {expected_type.__name__}, got {_type_name(value)}")
    return errors


def _validate_detail_container_types(detail: Any) -> list[str]:
    """Check ``detail{}``'s sub-keys are present with the right container type.

    Only runs its per-key checks when ``detail`` itself is a dict --
    ``_validate_required_top_level_keys`` already reports a non-dict
    ``detail`` as its own top-level type error, so this function returning
    early on that case avoids a confusing pile of secondary "detail.files
    missing" errors on top of the real, primary problem.
    """
    if not isinstance(detail, dict):
        return []

    errors: list[str] = []
    for key in _DETAIL_LIST_KEYS:
        if key not in detail:
            errors.append(f"detail is missing required key: {key!r}")
        elif not isinstance(detail[key], list):
            errors.append(f"detail.{key} must be a list, got {_type_name(detail[key])}")
    for key in _DETAIL_DICT_KEYS:
        if key not in detail:
            errors.append(f"detail is missing required key: {key!r}")
        elif not isinstance(detail[key], dict):
            errors.append(f"detail.{key} must be a dict, got {_type_name(detail[key])}")
    return errors


def _validate_files(files: Any) -> list[str]:
    """Spot-check ``detail.files[]`` item shape: each item needs at minimum
    ``path``, ``lang`` (per the task brief -- not every field files[] can
    carry, just the two structurally load-bearing ones)."""
    if not isinstance(files, list):
        return []  # already reported by _validate_detail_container_types

    errors: list[str] = []
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            errors.append(f"detail.files[{index}] must be an object, got {_type_name(item)}")
            continue
        for required in ("path", "lang"):
            if required not in item:
                errors.append(f"detail.files[{index}] missing required field: {required!r}")
    return errors


def _validate_entrypoints(entrypoints: Any) -> list[str]:
    """Spot-check ``detail.entrypoints[]``: each item needs ``path``, ``kind``,
    and ``kind`` must be one of cli/server/main (catching a stray
    descoped ``"build"`` value as an error)."""
    if not isinstance(entrypoints, list):
        return []

    errors: list[str] = []
    for index, item in enumerate(entrypoints):
        if not isinstance(item, dict):
            errors.append(f"detail.entrypoints[{index}] must be an object, got {_type_name(item)}")
            continue
        for required in ("path", "kind"):
            if required not in item:
                errors.append(f"detail.entrypoints[{index}] missing required field: {required!r}")
        kind = item.get("kind")
        if kind is not None and kind not in _VALID_ENTRYPOINT_KINDS:
            errors.append(
                f"detail.entrypoints[{index}].kind must be one of {sorted(_VALID_ENTRYPOINT_KINDS)}, got {kind!r}"
            )
    return errors


def _validate_stubs(stubs: Any) -> list[str]:
    """Spot-check ``detail.stubs[]``: each item needs ``path``, ``line``,
    ``marker``."""
    if not isinstance(stubs, list):
        return []

    errors: list[str] = []
    for index, item in enumerate(stubs):
        if not isinstance(item, dict):
            errors.append(f"detail.stubs[{index}] must be an object, got {_type_name(item)}")
            continue
        for required in ("path", "line", "marker"):
            if required not in item:
                errors.append(f"detail.stubs[{index}] missing required field: {required!r}")
    return errors


def _validate_config_files(config_files: Any) -> list[str]:
    """Spot-check ``detail.config_files[]``: each item needs at minimum
    ``path``, ``kind`` -- extra fields (notably the real, intentional
    ``keys`` field ``assemble._reshape_config_files`` adds -- see that
    module's docstring) are explicitly ALLOWED, not flagged as unexpected.
    This function only ever checks for the *presence* of required fields,
    never for the *absence* of anything else, so it can never reject an
    item for carrying more information than the minimum."""
    if not isinstance(config_files, list):
        return []

    errors: list[str] = []
    for index, item in enumerate(config_files):
        if not isinstance(item, dict):
            errors.append(f"detail.config_files[{index}] must be an object, got {_type_name(item)}")
            continue
        for required in ("path", "kind"):
            if required not in item:
                errors.append(f"detail.config_files[{index}] missing required field: {required!r}")
    return errors


def _validate_packages(packages: Any, files: Any) -> list[str]:
    """Check ``detail.packages[]`` (schema 1.1), including that every package is
    a scanned file and every ``depends_on`` entry names another package in the
    array: an edge to something that is not there is the false arrow this
    project exists to prevent."""
    if not isinstance(packages, list):
        return [f"detail.packages must be a list, got {_type_name(packages)}"]

    errors: list[str] = []
    scanned = _string_paths(files)
    known = _string_paths(packages)
    seen: set[str] = set()
    for index, item in enumerate(packages):
        label = f"detail.packages[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object, got {_type_name(item)}")
            continue
        path = item.get("path")
        if not isinstance(path, str):
            errors.append(f"{label}.path must be a string")
        elif path not in scanned:
            errors.append(f"{label}.path is not in detail.files: {path!r}")
        elif path in seen:
            errors.append(f"{label}.path is listed more than once: {path!r}")
        else:
            seen.add(path)
        if not is_package_name(item.get("name")):
            errors.append(f"{label}.name is not a valid package name: {item.get('name')!r}")
        if item.get("ecosystem") not in _VALID_PACKAGE_ECOSYSTEMS:
            errors.append(f"{label}.ecosystem must be one of {list(_VALID_PACKAGE_ECOSYSTEMS)}")
        errors.extend(_validate_depends_on(item.get("depends_on"), label=f"{label}.depends_on", own=path, known=known))
    return errors


def _validate_exports(exports: Any) -> list[str]:
    """Check ``detail.exports[]`` (schema 1.3): sorted, unique, plain names.
    The guide author reads them, so a name that is text rather than an
    identifier is refused here as it is in the scanner."""
    if not isinstance(exports, list):
        return [f"detail.exports must be a list, got {_type_name(exports)}"]
    bad = [name for name in exports if not is_plain_name(name)]
    if bad:
        return [f"detail.exports holds {len(bad)} item(s) that are not plain names, first {bad[0]!r}"]
    if exports != sorted(set(exports)):
        return ["detail.exports must be sorted and hold each name once"]
    return []


def _validate_depends_on(depends_on: Any, *, label: str, own: Any, known: set[str]) -> list[str]:
    if not isinstance(depends_on, list):
        return [f"{label} must be a list, got {_type_name(depends_on)}"]

    errors: list[str] = []
    seen: set[str] = set()
    for position, edge in enumerate(depends_on):
        if not isinstance(edge, dict) or not isinstance(edge.get("path"), str):
            errors.append(f"{label}[{position}] must be an object with a string 'path'")
            continue
        target = edge["path"]
        if target == own:
            errors.append(f"{label}[{position}] points at its own package")
        elif target not in known:
            errors.append(f"{label}[{position}] names a package that is not listed: {target!r}")
        elif target in seen:
            errors.append(f"{label}[{position}] is listed more than once: {target!r}")
        seen.add(target)
        if edge.get("kind") not in _VALID_DEPENDENCY_KINDS:
            errors.append(f"{label}[{position}].kind must be one of {list(_VALID_DEPENDENCY_KINDS)}")
    return errors


def _string_paths(items: Any) -> set[str]:
    """The ``path`` of every well-formed item in an array."""
    if not isinstance(items, list):
        return set()
    return {item["path"] for item in items if isinstance(item, dict) and isinstance(item.get("path"), str)}


def _validate_truncation_conditional_array(
    items: Any,
    *,
    truncation_applied: Any,
    collapsed_keys: frozenset[str],
    full_keys: frozenset[str],
    array_label: str,
) -> list[str]:
    """Shared shape check for the two truncation-conditional arrays
    (``import_edges[]`` and ``manifests[]`` -- see the module docstring's
    integration note). The check is deliberately ASYMMETRIC between the two
    ``truncation_applied`` states, for a reason discovered by direct
    reproduction against real ``parse_manifest()`` output (not just
    synthetic fixtures) -- read on before "simplifying" this back to a
    single exact-match check on both sides:

    - **Collapsed-expected side (``truncation_applied is True``): exact-set
      match.** ``manifests[]``'s collapsed key set (``{path, ecosystem}``)
      is a strict *subset* of its full key set (``{path, ecosystem,
      declared_dependencies, scripts}``), so a "missing keys" check alone
      can never catch a full-shaped manifest incorrectly surviving into a
      map that claims ``truncation_applied=True`` -- it has every
      collapsed-required key and then some, so nothing is ever reported
      "missing." Exact-set comparison (``frozenset(item) != collapsed_keys``)
      is the only check that catches this.

    - **Full-expected side (``truncation_applied`` is not ``True``): a
      required-subset check, NOT exact-match.** ``parse_manifest()``'s real
      output legitimately carries extra keys beyond the four "full" keys on
      degraded manifests: a malformed ``package.json``/``pom.xml`` sets
      ``warnings``; maps from before 2026-12-17 may also carry both
      ``confidence: "low"`` and ``warnings`` from a TOML fallback for Python
      without ``tomllib``, since removed (see ``manifests.py``). An earlier version of this function used
      exact-match on BOTH sides and was verified, by direct reproduction, to
      wrongly REJECT any map containing such a manifest with
      ``truncation_applied=False`` -- i.e. it broke the CLI for any repo
      with so much as one malformed manifest or one TOML manifest parsed
      without ``tomllib`` (Python <3.11). A subset check
      (``full_keys.issubset(actual_keys)``) still correctly rejects a
      collapsed-shaped item masquerading as full (it's missing
      ``declared_dependencies``/``scripts``, which IS reported as missing),
      while tolerating legitimate extra fields. ``import_edges[]``'s full
      shape never carries extras in practice (its six keys are always
      constructed as a fixed literal, never augmented), so this is
      behaviorally identical to exact-match there -- no change for that
      array's coverage.

    When ``truncation_applied`` is not itself a bool (already reported by
    the top-level type check), this still defaults to the untruncated
    (full) shape expectation -- an arbitrary but harmless choice, since a
    malformed ``truncation_applied`` already produces its own top-level
    error regardless of what this function decides.
    """
    if not isinstance(items, list):
        return []

    errors: list[str] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"{array_label}[{index}] must be an object, got {_type_name(item)}")
            continue
        actual_keys = frozenset(item)
        if truncation_applied is True:
            if actual_keys != collapsed_keys:
                errors.append(
                    f"{array_label}[{index}] does not match the collapsed (truncated) shape "
                    f"required for truncation_applied=True: "
                    f"expected keys {sorted(collapsed_keys)}, got {sorted(actual_keys)}"
                )
        else:
            if not full_keys.issubset(actual_keys):
                errors.append(
                    f"{array_label}[{index}] does not match the full (untruncated) shape "
                    f"required for truncation_applied={truncation_applied!r}: "
                    f"missing required keys {sorted(full_keys - actual_keys)} "
                    f"(has {sorted(actual_keys)})"
                )
    return errors


def _validate_import_edges(import_edges: Any, *, truncation_applied: Any) -> list[str]:
    """Spot-check ``detail.import_edges[]``, branching on
    ``truncation_applied`` per the module docstring's integration note."""
    return _validate_truncation_conditional_array(
        import_edges,
        truncation_applied=truncation_applied,
        collapsed_keys=_IMPORT_EDGE_COLLAPSED_KEYS,
        full_keys=_IMPORT_EDGE_FULL_KEYS,
        array_label="detail.import_edges",
    )


def _validate_manifests(manifests: Any, *, truncation_applied: Any) -> list[str]:
    """Spot-check ``detail.manifests[]``, branching on ``truncation_applied``
    per the module docstring's integration note."""
    return _validate_truncation_conditional_array(
        manifests,
        truncation_applied=truncation_applied,
        collapsed_keys=_MANIFEST_COLLAPSED_KEYS,
        full_keys=_MANIFEST_FULL_KEYS,
        array_label="detail.manifests",
    )


def validate(repo_map: Any) -> list[str]:
    """Structurally validate an assembled ``repo-map.json`` map.

    Args:
        repo_map: The full top-level dict as ``build_repo_map.py`` assembles
            it (``schema_version``, ``repo_root``, ``git_ref``,
            ``generated_at``, ``tool_versions``, ``truncation_applied``,
            ``pruning_notes``, ``summary``, ``detail``) -- see that script's
            ``main()`` for the literal construction this mirrors.

    Returns:
        A list of human-readable error strings, one per problem found. An
        empty list means the map passed every check this function performs.
        This function never raises on a malformed ``repo_map`` (including a
        non-dict input) -- every problem, however severe, is reported as an
        error string rather than an exception, since the whole point of a
        pre-write validation gate (Task 26) is to hand the caller a message
        to print, not a traceback.

    What is checked (see the module docstring for the full truncation-branch
    rationale): required top-level keys + types; ``detail``'s sub-keys are
    the right container type; item-shape spot checks for ``files[]``,
    ``entrypoints[]`` (including the ``kind`` enum), ``stubs[]``, and
    ``config_files[]`` (extra fields allowed); and, branching on
    ``truncation_applied``, item-shape checks for ``import_edges[]`` and
    ``manifests[]``. This is deliberately not an exhaustive per-field
    strict-shape validator (e.g. it does not check every optional field's
    type, and it never rejects an object for carrying extra fields beyond
    what is required) -- the goal, per the project's existing philosophy, is
    catching real structural violations (wrong type, missing required
    field, wrong shape for the truncation state) without rejecting
    reasonable variation.
    """
    if not isinstance(repo_map, dict):
        return [f"repo map must be an object, got {_type_name(repo_map)}"]

    errors: list[str] = []
    errors.extend(_validate_required_top_level_keys(repo_map))

    detail = repo_map.get("detail")
    errors.extend(_validate_detail_container_types(detail))

    if isinstance(detail, dict):
        errors.extend(_validate_files(detail.get("files")))
        errors.extend(_validate_entrypoints(detail.get("entrypoints")))
        errors.extend(_validate_stubs(detail.get("stubs")))
        errors.extend(_validate_config_files(detail.get("config_files")))
        if "packages" in detail:
            errors.extend(_validate_packages(detail["packages"], detail.get("files")))
        elif isinstance(version := repo_map.get("schema_version"), str) and version not in _VERSIONS_WITHOUT_PACKAGES:
            errors.append("detail is missing required key: 'packages'")
        if "exports" in detail:
            errors.extend(_validate_exports(detail["exports"]))
        elif isinstance(version := repo_map.get("schema_version"), str) and version not in _VERSIONS_WITHOUT_EXPORTS:
            errors.append("detail is missing required key: 'exports'")

        truncation_applied = repo_map.get("truncation_applied")
        errors.extend(_validate_import_edges(detail.get("import_edges"), truncation_applied=truncation_applied))
        errors.extend(_validate_manifests(detail.get("manifests"), truncation_applied=truncation_applied))

    return errors
