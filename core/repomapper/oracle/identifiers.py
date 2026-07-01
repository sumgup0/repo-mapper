"""Extract checkable claims from a guide.md's raw Markdown text (Task 32).

This is the first half of Milestone 8's identifier oracle (design doc's
anti-hallucination contract): before anything can be validated against the
scanned repo-map.json (``check``, Task 33), every claim a guide actually
*makes* about the repo's structure has to be pulled out of its Markdown
source first. This module does only the extraction -- it never judges
whether a claim is true.

The oracle operates on the guide's Markdown SOURCE, not rendered HTML.
``<!-- src: ... -->`` / ``<!-- why: ... -->`` HTML comments and fenced
```mermaid blocks survive Markdown-to-HTML rendering verbatim (M7's
``render_html.py`` / ``repomapper.render.markdown`` never touch HTML comment
or fenced-code-block content -- verified by
``core/tests/render/test_cli.py::test_html_comment_and_mermaid_survive_in_rendered_output``),
so scanning the Markdown source directly is equivalent to scanning the
rendered output for these two constructs, and is simpler: no HTML parser
needed, no risk of the renderer's own transformations (bold/italic/link
spans, HTML-escaping) getting in the way of matching.

Three extraction channels, each answering a different question:

- ``citations``: explicit, deliberate references a guide author places in
  ``<!-- src: ... -->`` / ``<!-- why: ... -->`` comments specifically so a
  tool (this oracle) can check them. These are never rendered visibly (HTML
  comments), so they carry no other purpose.
- ``mermaid_refs``: file- or Python-symbol-shaped tokens appearing as node
  labels inside fenced ```mermaid blocks. A flowchart node like
  ``A[core/a.py]`` or ``B[pkg.mod]`` is an implicit claim that
  ``core/a.py``/``pkg.mod`` are real -- diagram edges are exactly the
  "claims about dependency structure" this whole project exists to guard
  (see the milestone's framing: a diagram node claiming an edge to a module
  that isn't real is the failure mode this project prevents). Only
  bracketed/quoted node *label* content is inspected, not bare node ids or
  Mermaid's own syntax keywords -- see ``_MERMAID_LABEL_RE`` and
  ``_MERMAID_KEYWORDS``.
- ``prose_backticks``: every back-ticked `` `token` `` appearing in ordinary
  prose, outside of citations and mermaid fences. These are informal,
  frequently non-referential (a prose author might backtick a concept name,
  a config key, a CLI flag -- not necessarily a file or symbol) so they are
  kept as a separate, soft-only signal: Task 33's ``check`` only ever
  downgrades an unresolved prose-backtick token to an advisory, never a hard
  failure.

``citations`` and ``mermaid_refs`` together form ``hard`` -- the
deduplicated, sorted union Task 33 validates strictly (a citation or a
diagram-node reference is a deliberate, explicit claim; an unresolved one is
the exact fabrication this oracle exists to catch). ``prose_backticks`` never
contributes to ``hard``.

Note on ``Claims``/``Report`` being ``@dataclass``: every other M1-M7 module
returns a plain ``dict``, a ``List[Dict[str, Any]]``, or a bare tuple (e.g.
``extract_edges`` -> ``(edges, warnings)``, ``prune`` -> ``(detail,
truncation_applied, pruning_notes)``, ``validate`` -> ``List[str]``). This
module deliberately departs from that convention: a bare tuple of
(``hard_failures``, ``soft_flags``, ``ok``) is exactly the kind of
positional-return shape that's easy to destructure in the wrong order at a
call site with no error until the wrong field is misread as the wrong thing
-- and given this module's entire job is being a trustworthy pass/fail
signal, that's a worse risk here than the convenience of matching every
other module's shape. Named dataclass fields make a misordering a
type/attribute error at the call site instead of a silent logic bug. This is
a one-off exception, not a signal that dataclasses are now preferred
project-wide -- keep using the established tuple/dict/list conventions
elsewhere unless a future module has the same "wrong-field-read would be
dangerous" property this one does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

from repomapper.scan.imports_py import build_module_map

# --- Citations: <!-- src: ... --> / <!-- why: ... --> ----------------------
#
# Matches the *entire* HTML comment, capturing the prefix ("src" or "why")
# and the raw content after the colon separately so the content can be
# split on commas independently of which prefix introduced it. Comments are
# single-line in every observed usage (M7's fixtures, this milestone's
# brief) -- DOTALL is intentionally not set, so a malformed multi-line
# "<!--" with no matching "-->" on the same line is simply not matched
# rather than accidentally spanning into unrelated later content.
_CITATION_RE = re.compile(r"<!--\s*(src|why)\s*:\s*(.*?)\s*-->")

# --- Mermaid fences: ```mermaid ... ``` -------------------------------------
_MERMAID_FENCE_RE = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)

# Node/edge label content: text inside [...], (...), {...}, or "..." --
# Mermaid's own node-shape and label delimiters. This deliberately targets
# *label* content only (what a node is displayed as / annotated with), not
# bare node ids or arrows, so plumbing like "A --> B" never contributes a
# ref merely because "A" and "B" exist.
_MERMAID_LABEL_RE = re.compile(r'[\[({]"?([^\[\]({})"]+?)"?[\])}]|"([^"]+)"')

# A ref-shaped token: looks like a file path (handled separately, see
# _looks_like_file_ref) or a dotted/bare Python-identifier-style symbol
# (`pkg.mod`, `manifests`, `a.b.c`). This is deliberately permissive about
# what counts as "symbol-shaped" at the extraction stage -- Task 33's
# ``check`` is what actually decides whether a given token resolves to
# anything real; extraction only needs to avoid capturing obvious Mermaid
# syntax/keywords and punctuation-heavy label prose.
_DOTTED_SYMBOL_RE = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)*$")

# Mermaid syntax keywords / directions that must never be treated as a ref
# even though they are bare identifier-shaped tokens. Not exhaustive of all
# Mermaid syntax -- just the common flowchart/sequence-diagram vocabulary
# likely to appear as a bare (non-bracketed) word that _MERMAID_LABEL_RE
# might otherwise be tempted to match if used more loosely; kept as an
# explicit denylist since _MERMAID_LABEL_RE already restricts matching to
# label content, not bare words, so this is a second, defense-in-depth
# filter rather than the primary mechanism.
_MERMAID_KEYWORDS = frozenset(
    {
        "flowchart", "graph", "sequencediagram", "classdiagram", "statediagram",
        "erdiagram", "gantt", "pie", "journey", "gitgraph",
        "td", "tb", "bt", "rl", "lr",
        "subgraph", "end", "participant", "actor", "note", "loop", "alt",
        "else", "opt", "par", "and", "rect", "activate", "deactivate",
        "class", "state", "click", "style", "classdef", "linkstyle",
    }
)

# Recognized code-file extensions, for deciding whether a mermaid label or
# citation token "looks like a file" (contains a "/" is the other, stronger
# signal -- this extension list is the fallback for a bare filename with no
# directory component, e.g. a mermaid node labeled just "utils.py"). Mirrors
# repomapper.scan.languages.EXT_LANG's key set rather than importing it
# directly, since that dict is keyed for a different purpose (extension ->
# language name) and this only needs the key set; duplicating a short,
# stable list here avoids coupling this module's "does this look like a
# file" heuristic to languages.py's exact dict shape.
_CODE_EXTENSIONS = frozenset(
    {
        "py", "js", "jsx", "ts", "tsx", "go", "rs", "java", "rb", "php",
        "cs", "kt", "swift", "c", "h", "cc", "cpp", "hpp", "sh",
        "yaml", "yml", "toml", "json", "md",
    }
)


def _looks_like_file_ref(token: str) -> bool:
    """True if ``token`` looks like a file path (has a "/" or a code extension)."""
    if "/" in token:
        return True
    if "." in token:
        ext = token.rsplit(".", 1)[-1].lower()
        return ext in _CODE_EXTENSIONS
    return False


def _looks_like_symbol_ref(token: str) -> bool:
    """True if ``token`` looks like a dotted or bare Python-identifier symbol.

    Matches ``pkg.mod``, ``manifests``, ``a.b.c`` -- but excludes Mermaid's
    own syntax keywords (see ``_MERMAID_KEYWORDS``), checked
    case-insensitively since Mermaid keywords are conventionally written
    however the diagram author likes (``TD``, ``td``, ``Flowchart``, ...).
    """
    if not _DOTTED_SYMBOL_RE.match(token):
        return False
    return token.lower() not in _MERMAID_KEYWORDS


def _extract_citations(md: str) -> List[str]:
    """Extract every ``<!-- src: ... -->`` / ``<!-- why: ... -->`` path list.

    Each matched comment's content is split on commas and each piece
    stripped of surrounding whitespace; empty pieces (e.g. a trailing comma)
    are dropped.
    """
    citations: List[str] = []
    for _prefix, content in _CITATION_RE.findall(md):
        for piece in content.split(","):
            stripped = piece.strip()
            if stripped:
                citations.append(stripped)
    return citations


def _extract_mermaid_refs(md: str) -> List[str]:
    """Extract file-/symbol-shaped label tokens from every ```mermaid fence.

    Only bracketed/quoted node label content is inspected (see
    ``_MERMAID_LABEL_RE``); a matched label is kept as a ref only if it
    looks like a file path or a dotted/bare symbol and is not a Mermaid
    syntax keyword.
    """
    refs: List[str] = []
    for fence_body in _MERMAID_FENCE_RE.findall(md):
        for match in _MERMAID_LABEL_RE.finditer(fence_body):
            label = (match.group(1) or match.group(2) or "").strip()
            if not label:
                continue
            if _looks_like_file_ref(label) or _looks_like_symbol_ref(label):
                refs.append(label)
    return refs


def _extract_prose_backticks(md: str) -> List[str]:
    """Extract back-ticked tokens from ``md`` with citations/mermaid fences removed first.

    Citations (HTML comments) and mermaid fences are stripped from a working
    copy of ``md`` before back-tick scanning, so a back-ticked-looking
    substring inside either of those (there is none in practice for
    citations, but a mermaid label could coincidentally contain a backtick)
    is never double-counted as ordinary prose.
    """
    without_mermaid = _MERMAID_FENCE_RE.sub("", md)
    without_citations = _CITATION_RE.sub("", without_mermaid)
    return re.findall(r"`([^`]+)`", without_citations)


def _dedupe_sorted(items: List[str]) -> List[str]:
    return sorted(set(items))


@dataclass
class Claims:
    """Every checkable claim extracted from one guide.md's raw text.

    ``hard`` is the deduplicated, sorted union of ``citations`` +
    ``mermaid_refs`` -- the set Task 33's ``check`` validates strictly (an
    unresolved entry is a hard failure, modulo the ``ignored_paths``
    advisory carve-out). ``prose_backticks`` is a separate, soft-only
    channel and never contributes to ``hard``.
    """

    citations: List[str] = field(default_factory=list)
    mermaid_refs: List[str] = field(default_factory=list)
    prose_backticks: List[str] = field(default_factory=list)
    hard: List[str] = field(default_factory=list)


def extract_claims(md: str) -> Claims:
    """Extract every checkable claim from ``md`` (a guide's raw Markdown text).

    Returns a :class:`Claims` with ``citations``, ``mermaid_refs``,
    ``prose_backticks`` in first-seen order (not deduplicated -- a guide
    citing the same path twice is not an error at this stage), and ``hard``
    as the deduplicated, sorted union of ``citations`` + ``mermaid_refs``.
    See the module docstring for what each channel means and why prose
    backticks are kept separate.
    """
    citations = _extract_citations(md)
    mermaid_refs = _extract_mermaid_refs(md)
    prose_backticks = _extract_prose_backticks(md)
    hard = _dedupe_sorted(citations + mermaid_refs)
    return Claims(
        citations=citations,
        mermaid_refs=mermaid_refs,
        prose_backticks=prose_backticks,
        hard=hard,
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


def _resolve_ref(
    ref: str, file_paths: "set[str]", module_map: Dict[str, str], module_names: "set[str]"
) -> bool:
    """True if ``ref`` resolves against any of the three valid-reference sets."""
    if ref in file_paths:
        return True
    if ref in module_map:
        return True
    if ref in module_names:
        return True
    return False


def _is_under_ignored_path(ref: str, ignored_paths: List[str]) -> bool:
    """True if any path segment of ``ref`` matches an ``ignored_paths`` entry.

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
        return False
    ignored = frozenset(ignored_paths)
    segments = ref.split("/")[:-1]
    return any(segment in ignored for segment in segments)


@dataclass
class Report:
    """Result of validating one guide's claims against a scanned repo-map.json.

    ``ok`` is ``True`` iff ``hard_failures`` is empty -- ``soft_flags`` never
    affect ``ok`` (that is precisely what makes them "soft": an advisory a
    reader may want to double check, not a build-breaking problem).
    """

    hard_failures: List[str] = field(default_factory=list)
    soft_flags: List[str] = field(default_factory=list)
    ok: bool = True


def check(repo_map: Dict[str, Any], md: str) -> Report:
    """Validate every claim ``extract_claims(md)`` finds against ``repo_map``.

    Builds the three valid-reference sets once from ``repo_map["detail"]``
    (see the section comment above), then, for each item in
    ``extract_claims(md).hard``:

    - resolves against any of the three sets -> fine, no report entry.
    - else matches an ``ignored_paths`` entry -> ``soft_flags`` (advisory:
      the scanner deliberately never walked this path, so it may be a real
      file the scanner chose to skip rather than a fabrication).
    - else -> ``hard_failures``, with a message naming the exact unresolved
      reference.

    Every item in ``extract_claims(md).prose_backticks`` that does not
    resolve against any of the three sets is added to ``soft_flags`` (never
    ``hard_failures`` -- prose backticks are never hard-classified,
    regardless of ``ignored_paths``).

    Returns a :class:`Report` with ``ok`` set from ``hard_failures`` alone.
    """
    detail = repo_map["detail"]
    file_paths = {f["path"] for f in detail["files"]}
    module_map = build_module_map([f["path"] for f in detail["files"]])
    module_names = {m["name"] for m in detail["modules"]}
    ignored_paths = detail["ignored_paths"]

    claims = extract_claims(md)

    hard_failures: List[str] = []
    soft_flags: List[str] = []

    for ref in claims.hard:
        if _resolve_ref(ref, file_paths, module_map, module_names):
            continue
        if _is_under_ignored_path(ref, ignored_paths):
            soft_flags.append(
                f"advisory: '{ref}' is not in the scanned file set but matches an "
                f"ignored path ({', '.join(sorted(ignored_paths))}) -- may be real "
                f"but out of scan scope, not necessarily fabricated."
            )
            continue
        hard_failures.append(
            f"unresolved reference: '{ref}' does not match any scanned file, "
            f"module, or import-graph symbol -- likely fabricated."
        )

    for token in claims.prose_backticks:
        if _resolve_ref(token, file_paths, module_map, module_names):
            continue
        soft_flags.append(
            f"advisory: prose token '{token}' does not match any scanned file, "
            f"module, or import-graph symbol."
        )

    return Report(hard_failures=hard_failures, soft_flags=soft_flags, ok=not hard_failures)
