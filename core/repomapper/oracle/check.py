"""Validate a guide's claims against a scanned repo-map.json (Task 33).

``hard`` is the set that gets CHECKED, not the set that necessarily fails:
``check`` validates every member but classifies a few kinds of unresolved
member as advisory rather than build-breaking. What actually breaks a build
is an unresolved citation (any shape) or an unresolved dotted/slashed
mermaid ref. An unresolved BARE-WORD mermaid ref does not: a bare word in a
node label is ambiguous between a concept label written for a human reader
and a claim that a module by that name exists -- the same ambiguity that
already keeps prose back-ticks in the soft channel. See ``check`` for the
full classification order, including the ``ignored_paths`` and tool-artifact
carve-outs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from repomapper.oracle.claims import extract_claims
from repomapper.scan.imports_py import build_module_map
from repomapper.scan.ts_resolve import NODE_BUILTIN_SUBPATHS, NODE_BUILTINS

# Tokens that are real, meaningful things to write in a guide but are not,
# and can never be, part of the SCANNED file set -- so an unresolved one is
# never evidence of fabrication. A hard claim matching one of these is
# downgraded to an advisory rather than failing the build. Each entry's
# origin:
#
# - "external" / "(external)": assemble.py's own sentinel. A truncated map
#   collapses import_edges[] into {from_module, to_module, count} aggregates
#   and writes to_module: "(external)" for edges leaving the repo, so any
#   diagram drawn from a truncated map legitimately carries that node. (Both
#   spellings are listed because a mermaid node written A[(external)] has its
#   outer brackets consumed as node-shape syntax, yielding the bare
#   "external", while a citation or a quoted label preserves the parentheses.)
# - "repo-map.json", "coverage-oracle.json", "coverage-summary.json",
#   "guide.md", "guide.html": this tool's own input and output artifacts.
#   Guides describing the repo-mapper workflow name them constantly, and they
#   are generated INTO the artifacts directory rather than being scanned out
#   of the repo, so they never appear in detail.files[] even when they exist
#   on disk right next to the guide.
_KNOWN_TOOL_TOKENS = frozenset(
    {
        "external",
        "(external)",
        "repo-map.json",
        "guide.md",
        "guide.html",
        "coverage-oracle.json",
        "coverage-summary.json",
    }
)


# --- Task 33: validate claims against the scanned set -----------------------
#
# A ref is validated against THREE distinct, non-interchangeable sets
# reconstructed from repo_map["detail"] -- see this module's docstring and
# the milestone brief for the full "why three sets" rationale. In resolution
# order:
#
#   (a) exact match against a real file path (detail["files"][*]["path"])
#   (b) exact match against a key in the reconstructed Python dotted-module
#       namespace (build_module_map(files) -- NOT anything stored in
#       repo-map.json; reconstructed here so this oracle's notion of "valid
#       dotted symbol" exactly matches what the scanner itself used when
#       building import_edges[])
#   (c) exact match against a coarse module/directory grouping name
#       (detail["modules"][*]["name"] -- e.g. "core", ".", "docs"; these are
#       first-path-segment buckets from assemble.py's _module_name_for, NOT
#       Python dotted-module names)
#
# All three are tried for every ref regardless of its "shape" (a citation is
# free-form text; a mermaid ref could be either a file or a symbol) --
# trying all three is cheap (set membership) and correct: a ref that happens
# to look dotted but is actually a real file path (or vice versa) still
# resolves either way, rather than being routed down a single guessed path
# and incorrectly rejected.


def _resolve_ref(ref: str, file_paths: set[str], module_map: dict[str, str], module_names: set[str]) -> bool:
    """True if ``ref`` resolves against any of the three valid-reference sets."""
    if ref in file_paths:
        return True
    if ref in module_map:
        return True
    return ref in module_names


def _map_has_field(repo_map: dict[str, Any], field_path: str) -> bool:
    """True if ``field_path`` names a field of the map, as the reference docs
    write one: ``summary.stub_count``, or ``detail.files[].path`` for a key of
    the items of a list. One item having the key is enough, since some keys are
    optional; a pruned map no longer has the keys that pruning dropped. The
    value may be empty, zero or false: the field is still there to cite.
    """
    values: list[Any] = [repo_map]
    for segment in field_path.split("."):
        key = segment.removesuffix("[]")
        found = [value[key] for value in values if isinstance(value, dict) and key in value]
        if key != segment:
            found = [value for value in found if isinstance(value, list)]
        if not found:
            return False
        values = [item for value in found for item in value] if key != segment else found
    return True


def _matched_ignored_segment(ref: str, ignored_paths: list[str]) -> str | None:
    """The ``ignored_paths`` entry one of ``ref``'s directory segments matches.

    Returns the matched segment (so the advisory can name just that one
    rather than inlining the whole ignored list into every message), or
    ``None`` if no segment matches.

    ``detail["ignored_paths"]`` (assemble.py, sourced from
    ``inventory.DEFAULT_IGNORES``) is a list of bare *directory names*
    (``"node_modules"``, ``"vendor"``, ...), not path prefixes -- so "is
    ``ref`` under an ignored path" means "does any of ``ref``'s directory
    segments match one of these names," mirroring
    ``inventory._is_ignored_path``'s own predicate exactly (only the leading
    directory segments are checked, not the final filename segment, so a
    file merely *named* like an ignored directory is never treated as
    ignored). An empty ``ignored_paths`` (or a ref with no segment match)
    means this returns ``False`` -- the normal hard-failure rule applies.
    """
    if not ignored_paths:
        return None
    ignored = frozenset(ignored_paths)
    for segment in ref.split("/")[:-1]:
        if segment in ignored:
            return segment
    return None


def _is_bare_word(ref: str) -> bool:
    """True if ``ref`` is a single identifier-ish word: no ``/`` and no ``.``.

    A bare word extracted from a mermaid node label is ambiguous between a
    concept label a diagram author wrote for a human reader (``R["Repository"]``,
    or sequence-message text like ``validate(repo_map)`` yielding ``repo_map``)
    and an actual claim that a module by that name exists. Dotted (``pkg.mod``)
    and slashed (``core/a.py``) refs carry no such ambiguity -- nobody writes
    those as a decorative label -- so only the bare case is demoted; see
    ``check``.
    """
    return "/" not in ref and "." not in ref


# --- Names the map records besides files and modules (T11/T25, 2026-12-18) --
#
# A trial guide for a TypeScript monorepo drew 863 advisories, burying the
# few that mattered. About a quarter named something the map already records:
# a directory, a declared dependency, an npm script, an env key from an
# example file, a file's basename, or a Node built-in. These quiet the PROSE
# channel only. The hard channel gains directories alone, and only for
# diagram nodes: a node naming a real directory (``packages/db``) claims
# nothing false, while a citation is evidence and must name a file or module.
# Dependency, script and env names never satisfy the hard gate -- a declared
# dependency is not this repository's code.
#
# The names TypeScript files export (detail.exports, schema 1.3) join the same
# prose-only set. A symbol is not a file or module, so it never satisfies a
# citation or a diagram node; a bare-word node naming one keeps its advisory.
# On the trial guide this resolved 111 of the 657 prose advisories left after
# the names above (2026-12-18); most of the rest are class members, string
# values and column names, which the map does not record.


def _directories(file_paths: set[str]) -> set[str]:
    """Every directory that holds a scanned file, at any depth."""
    directories: set[str] = set()
    for path in file_paths:
        parts = path.split("/")
        directories.update("/".join(parts[:depth]) for depth in range(1, len(parts)))
    return directories


def _strings(value: Any) -> set[str]:
    return {item for item in value if isinstance(item, str)} if isinstance(value, list | dict) else set()


def _recorded_names(detail: dict[str, Any], file_paths: set[str]) -> set[str]:
    """Names the map records that a prose token may legitimately be.

    Every section is read defensively: validate() gates maps arriving through
    the CLI, but a direct caller may hand over a hand-built dict, and a
    collapsed manifest simply has no dependency or script names to offer.
    """
    names = set(NODE_BUILTINS) | set(NODE_BUILTIN_SUBPATHS)
    names.update(path.rsplit("/", 1)[-1] for path in file_paths)
    for section, keys in (("manifests", ("declared_dependencies", "scripts")), ("config_files", ("keys",))):
        records = detail.get(section)
        for record in records if isinstance(records, list) else []:
            if isinstance(record, dict):
                for key in keys:
                    names |= _strings(record.get(key))
    packages = detail.get("packages")
    for record in packages if isinstance(packages, list) else []:
        if isinstance(record, dict) and isinstance(record.get("name"), str):
            names.add(record["name"])
    exports = detail.get("exports")
    if isinstance(exports, list):
        names |= _strings(exports)
    return names


def _names_a_directory(ref: str, directories: set[str]) -> bool:
    return ref.removesuffix("/") in directories


def _shown(text: str) -> str:
    """``text`` with each non-printable character replaced by its Python escape.

    check_identifiers.py prints the messages to a terminal, and a citation entry
    can hold escape sequences and line breaks that would erase or forge the
    checker's lines. Printable non-ASCII letters stay as written.
    """
    return "".join(char if char.isprintable() else char.encode("unicode_escape").decode("ascii") for char in text)


@dataclass
class Report:
    """Result of validating one guide's claims against a scanned repo-map.json.

    ``ok`` is ``True`` iff ``hard_failures`` is empty -- ``soft_flags`` never
    affect ``ok`` (that is precisely what makes them "soft": an advisory a
    reader may want to double check, not a build-breaking problem).
    """

    hard_failures: list[str] = field(default_factory=list)
    soft_flags: list[str] = field(default_factory=list)
    ok: bool = True


def check(repo_map: dict[str, Any], md: str) -> Report:
    """Validate every claim ``extract_claims(md)`` finds against ``repo_map``.

    Builds the three valid-reference sets once from ``repo_map["detail"]``
    (see the section comment above), then, for each item in
    ``extract_claims(md).hard``:

    - resolves against any of the three sets -> fine, no report entry.
    - else names a directory holding a scanned file and is not a citation ->
      fine (a diagram node per package; see ``_directories``).
    - else matches ``_KNOWN_TOOL_TOKENS`` -> ``soft_flags`` (advisory: this
      tool's own sentinel or artifact names are real, meaningful things to
      write in a guide, but are not and never can be part of the scanned
      set, so an unresolved one is not evidence of fabrication).
    - else matches an ``ignored_paths`` entry -> ``soft_flags`` (advisory:
      the scanner deliberately never walked this path, so it may be a real
      file the scanner chose to skip rather than a fabrication).
    - else is a BARE-WORD mermaid ref (no ``/``, no ``.``, and not also
      written as a citation) -> ``soft_flags``, for the ambiguity reason in
      ``_is_bare_word``. A bare word that RESOLVES still counts as verified
      -- this only changes what an UNRESOLVED one costs.
    - else -> ``hard_failures``, with a message naming the exact unresolved
      reference.

    So the hard channel is: citations (any shape -- a citation is a
    deliberate, explicit claim regardless of how it looks) plus dotted or
    slashed mermaid refs. Bare-word mermaid refs join the soft channel.

    Every distinct entry of a ``scan:`` citation must name a field of
    ``repo_map`` (``_map_has_field``); any other is a hard failure, with none of
    the advisory cases above.

    Every item in ``extract_claims(md).prose_backticks`` that does not
    resolve against any of the three sets is added to ``soft_flags`` (never
    ``hard_failures`` -- prose backticks are never hard-classified,
    regardless of ``ignored_paths``). A prose token that names a directory or
    another name the map records (``_recorded_names``), a TypeScript exported
    name included, is not flagged.

    Returns a :class:`Report` with ``ok`` set from ``hard_failures`` alone.
    """
    detail = repo_map["detail"]
    file_paths = {f["path"] for f in detail["files"]}
    module_map = build_module_map([f["path"] for f in detail["files"]])
    module_names = {m["name"] for m in detail["modules"]}
    directories = _directories(file_paths)

    # A non-list ignored_paths (e.g. a bare string) would be frozenset()-ed
    # into a set of CHARACTERS downstream, silently downgrading any hard
    # failure whose directory segments happen to be single characters.
    # validate() is the real gate for anything arriving via the CLI; this
    # guards direct-API callers handing over a hand-built dict.
    ignored_paths = detail["ignored_paths"]
    if not isinstance(ignored_paths, list):
        ignored_paths = []

    claims = extract_claims(md)

    # A ref written as BOTH a citation and a bare mermaid label stays hard:
    # the citation is the deliberate claim, and the label's ambiguity does
    # not retract it.
    cited = set(claims.citations)

    hard_failures: list[str] = []
    soft_flags: list[str] = []

    # Messages show guide text through _shown; the comparisons use it raw.
    for ref in claims.hard:
        if _resolve_ref(ref, file_paths, module_map, module_names):
            continue
        if ref not in cited and _names_a_directory(ref, directories):
            continue
        if ref in _KNOWN_TOOL_TOKENS:
            soft_flags.append(f"advisory: '{_shown(ref)}' is a tool artifact or sentinel, not part of the scanned set.")
            continue
        ignored_segment = _matched_ignored_segment(ref, ignored_paths)
        if ignored_segment is not None:
            soft_flags.append(
                f"advisory: '{_shown(ref)}' is not in the scanned file set but sits under "
                f"the ignored path segment '{_shown(ignored_segment)}' -- may be real but "
                f"out of scan scope, not necessarily fabricated."
            )
            continue
        if ref not in cited and _is_bare_word(ref):
            soft_flags.append(
                f"advisory: diagram label '{_shown(ref)}' is a bare word that does not match "
                f"any scanned file, module, or import-graph symbol -- may be a concept "
                f"label rather than a claim about the repo."
            )
            continue
        hard_failures.append(
            f"unresolved reference: '{_shown(ref)}' does not match any scanned file, "
            f"module, or import-graph symbol -- likely fabricated."
        )

    hard_failures.extend(
        f"unknown map field: '{_shown(name)}' is not in repo-map.json."
        for name in sorted(set(claims.scan_fields))
        if not _map_has_field(repo_map, name)
    )

    recorded = _recorded_names(detail, file_paths)
    for token in claims.prose_backticks:
        if _resolve_ref(token, file_paths, module_map, module_names):
            continue
        if token in recorded or _names_a_directory(token, directories) or token.startswith("node:"):
            continue
        soft_flags.append(
            f"advisory: prose token '{_shown(token)}' does not match any scanned file, module, or import-graph symbol."
        )

    return Report(hard_failures=hard_failures, soft_flags=soft_flags, ok=not hard_failures)
