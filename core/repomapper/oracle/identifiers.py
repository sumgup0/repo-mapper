"""Extract checkable claims from a guide.md's raw Markdown text (Task 32).

This is the first half of Milestone 8's identifier oracle (design doc's
anti-hallucination contract): before anything can be validated against the
scanned repo-map.json (``check``, Task 33), every claim a guide actually
*makes* about the repo's structure has to be pulled out of its Markdown
source first. This module does only the extraction -- it never judges
whether a claim is true.

The oracle operates on the guide's Markdown SOURCE, not rendered HTML.
``<!-- src: ... -->`` / ``<!-- why: ... -->`` HTML comments and fenced
```mermaid blocks keep their meaning through Markdown-to-HTML rendering (M7's
``render_html.py`` copies a closed HTML comment and only HTML-escapes a fence,
which mermaid.js decodes again -- see
``core/tests/render/test_cli.py::test_html_comment_and_mermaid_survive_in_rendered_output``),
so scanning the Markdown source directly is equivalent to scanning the
rendered output for these two constructs, and is simpler: no HTML parser
needed, no risk of the renderer's own transformations (bold/italic/link
spans, HTML-escaping) getting in the way of matching.

Scanning the source rather than the HTML does carry one obligation: this
module has to decide "is this a mermaid fence?" the same way the renderer
does, or the two halves of the tool disagree about what the guide even
says. ``_scan_fences`` mirrors ``repomapper.render.blocks``'s fence state
machine exactly for that reason -- see the comment above ``_FENCE_OPEN_RE``
for the full list of semantics being replicated and what each divergence
would cost.

Four extraction channels, each answering a different question:

- ``citations``: explicit, deliberate references a guide author places in
  ``<!-- src: ... -->`` / ``<!-- why: ... -->`` comments specifically so a
  tool (this oracle) can check them. These are never rendered visibly (HTML
  comments), so they carry no other purpose.
- ``scan_fields``: the entries of ``<!-- scan: ... -->`` comments, which cite
  the map itself for a number the scanner produced. Each names a field of
  repo-map.json (``detail.files``), so it is checked against the map's own keys
  and never against files, and a file never satisfies it. ``check`` confirms
  that the field exists, not that the number in the sentence is right.
- ``mermaid_refs``: file- or Python-symbol-shaped tokens appearing as node
  labels inside fenced ```mermaid blocks. A flowchart node like
  ``A[core/a.py]`` or ``B[pkg.mod]`` is an implicit claim that
  ``core/a.py``/``pkg.mod`` are real -- diagram edges are exactly the
  "claims about dependency structure" this whole project exists to guard
  (see the milestone's framing: a diagram node claiming an edge to a module
  that isn't real is the failure mode this project prevents). Bracketed/quoted
  node *label* content is inspected, never Mermaid's own syntax keywords --
  see ``_MERMAID_LABEL_RE`` and ``_MERMAID_KEYWORDS``. In a ``sequenceDiagram`` the displayed participant
  names are inspected too, since they carry no brackets -- see
  ``_extract_sequence_participants``. In a flowchart, an unlabelled node id
  with a "/" or "." is displayed as the node's text, so it is inspected as
  well -- see ``_extract_flowchart_bare_tokens``.
- ``prose_backticks``: every back-ticked `` `token` `` appearing in ordinary
  prose, outside of citations and mermaid fences. These are informal,
  frequently non-referential (a prose author might backtick a concept name,
  a config key, a CLI flag -- not necessarily a file or symbol) so they are
  kept as a separate, soft-only signal: Task 33's ``check`` only ever
  downgrades an unresolved prose-backtick token to an advisory, never a hard
  failure.

``citations`` and ``mermaid_refs`` together form ``hard`` -- the
deduplicated, sorted union Task 33 validates (a citation or a diagram-node
reference is a deliberate, explicit claim; an unresolved one is the exact
fabrication this oracle exists to catch). ``prose_backticks`` never
contributes to ``hard``, and neither does ``scan_fields``: an unknown field is
a hard failure too, but it resolves against a different set.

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
from typing import Any

from repomapper.scan.imports_py import build_module_map
from repomapper.scan.ts_resolve import NODE_BUILTIN_SUBPATHS, NODE_BUILTINS

# --- Citations: <!-- src: ... --> / <!-- why: ... --> / <!-- scan: ... --> --
#
# ``_citation_matches`` finds the *entire* HTML comment, capturing the prefix
# ("src", "why", "scan") and the raw content after the colon separately so the
# content can be split on commas independently of which prefix introduced it.
#
# Any letter case and multi-line comments both count, because the renderer
# accepts more than the single-line lowercase form: it copies ANY HTML comment through
# verbatim and explicitly supports comments spanning multiple lines
# (blocks.py's module docstring). So "<!-- SRC: a.py -->" and
#
#     <!-- src:
#       a.py,
#       b.py
#     -->
#
# both reach guide.html looking exactly as authoritative as the canonical
# form, and an oracle that silently declines to validate them is the same
# false negative as not seeing them at all. A comment ends at the first "-->",
# so a malformed "<!--" with no closer anywhere still matches nothing rather
# than swallowing the rest of the document.
#
# A scanner rather than the regex it replaced (audit, 2026-12-22):
# ``<!--\s*(src|why|scan)\s*:\s*(.*?)\s*-->`` rescanned to the end of the text
# for every opener with no closer, so a guide of many unclosed openers took
# time growing with the square of its size. The scanner returns exactly what
# that regex's matches did, which the tests check against the old pattern.
_CITATION_HEAD_RE = re.compile(r"\s*(src|why|scan)\s*:", re.IGNORECASE)

# --- Fenced blocks: mirrored from the renderer's own state machine ----------
#
# These two patterns and the walker below (``_scan_fences``) replicate
# ``repomapper.render.blocks``'s fence handling EXACTLY, character for
# character. That equivalence is load-bearing, not cosmetic: the oracle must
# scan precisely the fences the renderer draws as diagrams. A fence the
# renderer draws but this module skips is a silent false negative (a guide
# ships fabricated diagram nodes with ok=true); a fence this module scans but
# the renderer never draws is a false positive (hard failures for text no
# reader ever sees as a diagram). The earlier single-regex approach
# (``r"```mermaid\n(.*?)```"``, DOTALL) diverged in both directions at once:
# it missed a ```mermaid opener with a trailing space or tab (which the
# renderer DOES draw), and it matched openers the renderer does not treat as
# mermaid fences at all -- indented ones, four-backtick ones, and openers
# sitting inside an already-open ```python block that merely documents
# mermaid syntax.
#
# The exact semantics being mirrored (see blocks.py's ``render_markdown``):
#
# - An opener must start at column 0 (no indentation), be exactly three
#   backticks, and carry a non-whitespace info string followed only by
#   optional trailing whitespace. So "````mermaid" has info "`mermaid" (not
#   "mermaid"), "  ```mermaid" is not an opener at all, and
#   "```mermaid extra" is not an opener at all (the trailing words fail the
#   ``\s*$`` tail) -- all three render as something other than a diagram.
# - A closer must be exactly three backticks plus optional trailing
#   whitespace; an info-carrying line never closes an open fence, so an
#   opener appearing inside an open fence is body text.
# - An unterminated fence at EOF still yields everything collected so far.
# - HTML comments are recognized BEFORE fences and may span lines, so a
#   fence-opener-looking line inside a multi-line comment is comment text,
#   not an opener.
#
# Duplicated here rather than imported from ``repomapper.render.blocks``
# because the oracle deliberately does not depend on the renderer (it scans
# Markdown source, never rendered HTML -- see the module docstring), matching
# how ``_CODE_EXTENSIONS`` below mirrors ``languages.EXT_LANG``'s key set
# instead of importing it. The duplication is guarded against drift by the
# renderer/oracle agreement tests in
# ``core/tests/oracle/test_identifiers.py``, which assert the biconditional
# directly for every edge case above.
_FENCE_OPEN_RE = re.compile(r"^```(\S*)\s*$")
_FENCE_CLOSE_RE = re.compile(r"^```\s*$")
_HTML_COMMENT_START_RE = re.compile(r"^\s*<!--")
_HTML_COMMENT_END_RE = re.compile(r"-->\s*$")

# An inline code span (`token`). Stripped before citation scanning so a
# citation written as a prose EXAMPLE -- `<!-- src: x -->` -- is never
# mistaken for a real citation; see ``_extract_citations``. A span never
# crosses a line break: a lone backtick earlier in the guide would otherwise
# pair with one paragraphs later and swallow a real citation in between.
_INLINE_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")

# A prose line that ends in one complete HTML comment. Mirrors blocks.py's
# ``_TRAILING_HTML_COMMENT_RE`` (same duplication rule as the fence patterns
# above): the renderer splits such a line and emits the comment verbatim, so
# the comment is a real citation and its backticks are not a prose example.
# ``_split_trailing_comment`` is that pattern as a linear scan; this is the
# closer search it uses.
_COMMENT_CLOSE_RE = re.compile(r"--!?>")

# Node/edge label content: text inside [...], (...), {...}, or "..." --
# Mermaid's own node-shape and label delimiters. This deliberately targets
# *label* content only (what a node is displayed as / annotated with), not
# bare node ids or arrows, so plumbing like "A --> B" never contributes a
# ref merely because "A" and "B" exist.
_MERMAID_LABEL_RE = re.compile(r'[\[({]"?([^\[\]({})"]+?)"?[\])}]|"([^"]+)"')

# A line-break tag inside a label is layout, not text: without this the "/" of
# "<br/>" made a multi-word concept label look like a path and hard-fail.
_LINE_BREAK_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)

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
# fmt: off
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
# fmt: on

# Recognized code-file extensions, for deciding whether a mermaid label or
# citation token "looks like a file" (contains a "/" is the other, stronger
# signal -- this extension list is the fallback for a bare filename with no
# directory component, e.g. a mermaid node labeled just "utils.py"). Mirrors
# repomapper.scan.languages.EXT_LANG's key set rather than importing it
# directly, since that dict is keyed for a different purpose (extension ->
# language name) and this only needs the key set; duplicating a short,
# stable list here avoids coupling this module's "does this look like a
# file" heuristic to languages.py's exact dict shape.
# fmt: off
_CODE_EXTENSIONS = frozenset(
    {
        "py", "js", "jsx", "mjs", "cjs", "ts", "tsx", "go", "rs", "java",
        "rb", "php", "cs", "kt", "swift", "c", "h", "cc", "cpp", "hpp", "sh",
        "yaml", "yml", "toml", "json", "md",
    }
)
# fmt: on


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


def _scan_fences(md: str) -> tuple[list[str], str, str]:
    """Walk ``md``'s fenced blocks exactly as the renderer's state machine does.

    Returns ``(mermaid_bodies, outside_text, citation_text)``:

    - ``mermaid_bodies``: the body of every fence whose info string is
      exactly ``"mermaid"`` -- i.e. exactly the fences the renderer emits as
      ``<pre class="mermaid">`` -- in document order.
    - ``outside_text``: ``md`` with every fenced block (opener line, body,
      and closer line) removed, remaining lines rejoined with newlines.
      HTML comments survive here untouched, since citations live in them.
    - ``citation_text``: ``outside_text`` with inline code spans removed
      line by line, except on the lines of an HTML comment block and inside
      a complete comment that ends a prose line. Those are the comments the
      renderer emits verbatim, so a backtick there is part of a real comment,
      never the edge of a prose example.

    Fences are walked SEQUENTIALLY, so an opener-shaped line appearing while
    a fence is already open is body text rather than a new fence -- the
    property a single regex over the whole document cannot express. See the
    ``_FENCE_OPEN_RE``/``_FENCE_CLOSE_RE`` comment above for the full list of
    semantics being mirrored and why.

    This one walker serves all three extraction channels: mermaid bodies for
    ``_extract_mermaid_refs``, ``citation_text`` for ``_extract_citations``
    and ``outside_text`` for ``_extract_prose_backticks`` (neither of which
    may ever see fenced-code content -- a citation written as a code example
    is not a citation, and a code fence's own delimiters otherwise pair with
    back-ticks in the code body to manufacture nonsense prose tokens).
    """
    lines = md.split("\n")
    total = len(lines)
    mermaid_bodies: list[str] = []
    outside_lines: list[str] = []
    citation_lines: list[str] = []

    index = 0
    while index < total:
        line = lines[index]

        # HTML comments are recognized before fences (blocks.py checks them
        # first) and may span lines, so a fence-opener-looking line inside
        # one is comment text, not an opener. Comments are kept in
        # outside_text -- they are where citations live.
        if _HTML_COMMENT_START_RE.match(line):
            outside_lines.append(line)
            citation_lines.append(line)
            while not _HTML_COMMENT_END_RE.search(lines[index]) and index + 1 < total:
                index += 1
                outside_lines.append(lines[index])
                citation_lines.append(lines[index])
            index += 1
            continue

        open_match = _FENCE_OPEN_RE.match(line)
        if not open_match:
            outside_lines.append(line)
            citation_lines.append(_without_prose_code_spans(line))
            index += 1
            continue

        info_string = open_match.group(1)
        body: list[str] = []
        index += 1
        while index < total and not _FENCE_CLOSE_RE.match(lines[index]):
            body.append(lines[index])
            index += 1
        # Consume the closing fence line if there is one; an unterminated
        # fence at EOF still yields everything collected so far.
        if index < total:
            index += 1
        if info_string == "mermaid":
            mermaid_bodies.append("\n".join(body))

    return mermaid_bodies, "\n".join(outside_lines), "\n".join(citation_lines)


def _without_prose_code_spans(line: str) -> str:
    """``line`` with its inline code spans removed, except inside a trailing comment."""
    trailing = _split_trailing_comment(line)
    if trailing is None:
        return _INLINE_CODE_SPAN_RE.sub("", line)
    text, comment = trailing
    return _INLINE_CODE_SPAN_RE.sub("", text) + " " + comment


def _split_trailing_comment(line: str) -> tuple[str, str] | None:
    """``(text, comment)`` if one-line ``line`` is prose ending in a complete HTML comment.

    Equal to matching
    ``^(?P<text>.*\\S)\\s*(?P<comment><!--(?!-?>)(?:(?!--!?>).)*-->)\\s*$``, and
    the same steps as the function of this name in blocks.py: the comment ends
    at the first "-->" or "--!>" after its opener, and that must be the "-->"
    ending the line.
    """
    stripped = line.rstrip()
    if not stripped.endswith("-->"):
        return None
    # Only the rightmost opener needs checking: an earlier opener's content
    # would contain whatever made the rightmost one fail.
    opener = stripped.rfind("<!--", 0, len(stripped) - 3)
    if opener == -1 or stripped.startswith((">", "->"), opener + 4):
        return None
    closer = _COMMENT_CLOSE_RE.search(stripped, opener + 4)
    if closer is None or closer.start() != len(stripped) - 3:
        return None
    text = stripped[:opener].rstrip()
    return (text, stripped[opener:]) if text else None


def _citation_matches(text: str) -> list[tuple[int, int, str, str]]:
    """``(start, end, prefix, content)`` of every citation comment in ``text``, in order.

    ``content`` is the text between the colon and the first "-->", stripped.
    """
    matches: list[tuple[int, int, str, str]] = []
    position = 0
    while (opener := text.find("<!--", position)) != -1:
        head = _CITATION_HEAD_RE.match(text, opener + 4)
        if head is None:
            position = opener + 1
            continue
        closer = text.find("-->", head.end())
        if closer == -1:
            # No later opener has a closer either.
            break
        matches.append((opener, closer + 3, head.group(1), text[head.end() : closer].strip()))
        position = closer + 3
    return matches


def _extract_citations(citation_text: str) -> tuple[list[str], list[str]]:
    """Extract every citation entry, as ``(citations, scan_fields)``: the paths of
    ``src:`` and ``why:`` comments, and the map fields of ``scan:`` comments.

    Each matched comment's content is split on commas and each piece
    stripped of surrounding whitespace (newlines included, so a multi-line
    citation's entries come out clean). One pair of wrapping backticks is
    then removed, since `` <!-- src: `a.py` --> `` still cites ``a.py``;
    empty pieces (e.g. a trailing comma) are dropped.

    ``citation_text`` comes from ``_scan_fences``: every fenced block is
    removed and inline code spans are stripped outside comment blocks, so a
    citation written as an EXAMPLE -- inside a fence, or back-ticked in prose
    as `` `<!-- src: x -->` `` -- never becomes a real claim about a file
    named "x".
    """
    citations: list[str] = []
    scan_fields: list[str] = []
    for _, _, prefix, content in _citation_matches(citation_text):
        entries = scan_fields if prefix.lower() == "scan" else citations
        for piece in content.split(","):
            stripped = piece.strip()
            if len(stripped) >= 2 and stripped[0] == stripped[-1] == "`":
                stripped = stripped[1:-1].strip()
            if stripped:
                entries.append(stripped)
    return citations, scan_fields


def _extract_mermaid_refs(mermaid_bodies: list[str]) -> list[str]:
    """Extract file-/symbol-shaped label tokens from every ```mermaid fence body.

    Takes the fence bodies ``_scan_fences`` collected (not raw Markdown), so
    the set of fences inspected is exactly the set the renderer draws as
    diagrams. Bracketed/quoted node label content is inspected (see
    ``_MERMAID_LABEL_RE``), after ``_normalize_label``; so are the displayed
    participant names of a sequence diagram and the unlabelled tokens a
    flowchart displays. A token is kept as a ref only if it looks like a file
    path or a dotted/bare symbol and is not a Mermaid syntax keyword.
    """
    refs: list[str] = []
    for fence_body in mermaid_bodies:
        for match in _MERMAID_LABEL_RE.finditer(fence_body):
            label = _normalize_label(match.group(1) or match.group(2) or "")
            if not label:
                continue
            if _looks_like_file_ref(label) or _looks_like_symbol_ref(label):
                refs.append(label)
        diagram_type = _diagram_type(fence_body)
        if diagram_type == "sequencediagram":
            for name in _extract_sequence_participants(fence_body):
                if name and (_looks_like_file_ref(name) or _looks_like_symbol_ref(name)):
                    refs.append(name)
        elif diagram_type == "graph" or diagram_type.startswith("flowchart"):
            for token in _extract_flowchart_bare_tokens(fence_body):
                if _looks_like_file_ref(token) or _looks_like_symbol_ref(token):
                    refs.append(token)
    return refs


def _normalize_label(label: str) -> str:
    """The text a label displays: line-break tags become spaces, shape slashes go.

    ``[/text/]``, ``[\\text\\]``, ``[/text\\]`` and ``[\\text/]`` are Mermaid's
    parallelogram and trapezoid shapes; the outer slashes draw the shape and are
    not part of the text.
    """
    label = _LINE_BREAK_TAG_RE.sub(" ", label).strip()
    if len(label) > 2 and label[0] in "/\\" and label[-1] in "/\\":
        label = label[1:-1].strip()
    return label


# --- sequenceDiagram participants (trial finding T21, 2026-12-18) ----------
#
# A participant line has no brackets or quotes, so _MERMAID_LABEL_RE never
# sees it: before this, a guide could name a nonexistent file as a
# participant and pass with no flag, while the same path as a flowchart node
# hard-failed. The cookbook calls participants "the hard claims".
#
# What is displayed is what is claimed, so the extracted token is the one a
# reader sees: the alias text for "participant ID as TEXT", the name itself
# for a bare "participant NAME", and the name itself for a participant that
# is never declared but used in a message (Mermaid 11 creates it on first
# use). Declared ids are plumbing, like flowchart node ids, and are skipped.
# The usual _looks_like_file_ref/_looks_like_symbol_ref filter then applies,
# so "as Gmail mailbox" never enters the checked set and "as Operator" is a
# bare word that check() files as advisory.
#
# Mermaid 11.16 (core/assets/MERMAID_VERSION) is the grammar mirrored here:
# "participant"/"actor", optionally after "create", and an optional
# "@{...}" metadata block after the name. Arrows are its ten message
# arrows, optionally followed by a "+"/"-" activation marker. A name that
# itself contains an arrow-shaped run (e.g. "a-xb") splits where Mermaid's
# own lexer would also misread it.
_PARTICIPANT_RE = re.compile(r"^\s*(?:create\s+)?(?:participant|actor)\s+(.+?)\s*$")
_PARTICIPANT_ALIAS_RE = re.compile(r"^(.+?)\s+as\s+(.+)$")
_PARTICIPANT_METADATA_RE = re.compile(r"@\{.*\}$")
_SEQUENCE_ARROW = r"(?:<<-->>|<<->>|-->>|->>|-->|->|--x|-x|--\)|-\))"
_SEQUENCE_MESSAGE_RE = re.compile(r"^\s*(.+?)\s*" + _SEQUENCE_ARROW + r"\s*[+-]?\s*([^:]+?)\s*:")


def _lines_after_frontmatter(fence_body: str) -> list[str]:
    """The lines of a mermaid body after its ``---`` frontmatter block, if any."""
    lines = fence_body.split("\n")
    index = 0
    if lines and lines[0].strip() == "---":
        index = 1
        while index < len(lines) and lines[index].strip() != "---":
            index += 1
        index += 1
    return lines[index:]


def _diagram_type(fence_body: str) -> str:
    """Return the lowercased first keyword of a mermaid body, past frontmatter and comments."""
    for line in _lines_after_frontmatter(fence_body):
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        return stripped.split()[0].lower()
    return ""


def _extract_sequence_participants(fence_body: str) -> list[str]:
    """Return the displayed name of every participant in a sequenceDiagram body."""
    declared_ids: set[str] = set()
    displayed: list[str] = []
    for line in fence_body.split("\n"):
        declaration = _PARTICIPANT_RE.match(line)
        if declaration:
            spec = declaration.group(1)
            alias = _PARTICIPANT_ALIAS_RE.match(spec)
            if alias:
                declared_ids.add(_PARTICIPANT_METADATA_RE.sub("", alias.group(1)).strip())
                displayed.append(alias.group(2).strip().strip('"'))
            else:
                name = _PARTICIPANT_METADATA_RE.sub("", spec).strip()
                declared_ids.add(name)
                displayed.append(name)
            continue
        message = _SEQUENCE_MESSAGE_RE.match(line)
        if message:
            for name in (message.group(1).strip(), message.group(2).strip()):
                if name not in declared_ids:
                    displayed.append(name)
    return displayed


# --- Unlabelled flowchart tokens (audit, 2026-12-22) ------------------------
#
# Mermaid draws an unlabelled node id as the node's text, so in
# "core/fake.py --> pkg.fake_mod" both ids are displayed claims, while
# _MERMAID_LABEL_RE only ever saw bracketed or quoted text. The walker below
# finds the single tokens a flowchart displays without brackets: node ids that
# never receive a label, one-token "|...|" edge labels, and unbracketed subgraph
# titles. It is conservative because a false hard failure is costly: only a
# token with a "/" or "." is kept, multi-word text is never sub-extracted (the
# cookbook's rule that the oracle does not pull a path out of prose), and
# directive statements (style, classDef, click, ...) are skipped whole.
# fmt: off
_FLOWCHART_SKIP_WORDS = frozenset(
    {
        "end", "direction", "classdef", "class", "style", "linkstyle", "click",
        "acctitle", "acctitle:", "accdescr", "accdescr:",
    }
)
# fmt: on
_QUOTED_STRING_RE = re.compile(r'"[^"]*"')
_PIPE_EDGE_LABEL_RE = re.compile(r"\|([^|]*)\|")
_INNERMOST_BRACKET_RE = re.compile(r"\[[^\[\]]*\]|\([^()]*\)|\{[^{}]*\}")
_LABEL_MARKER = "\x00"
# ";" and "&" separate statements and fan-out targets; the rest is a link
# operator: "--", "==", "-.-", "~~~" families, with an optional "<" or "o"/"x"
# head on either end (an "o"/"x" head only when whitespace sets it apart from
# an id that merely ends in that letter).
_FLOWCHART_SPLIT_RE = re.compile(r"[;&]|(?:<|(?<=\s)[ox])?(?:-{2,}|={2,}|-\.+-?|\.+-|~{3,})(?:>|[ox](?=\s|$))?")
_CLASS_SUFFIX_RE = re.compile(r":::\S+")
# Left over from syntax this walker does not model, such as the asymmetric
# shape "A>text]": a token holding one of these is not a bare id.
_NOT_IN_A_BARE_TOKEN = frozenset('[](){}<>|"')


def _flowchart_statements(line: str) -> list[str]:
    """Split one flowchart line on the ";" that end statements.

    A ";" inside a quoted string or a bracketed label is text. Without the
    split, whatever followed "graph LR;" or "style A fill:#fff;" on the same
    line went unread with the header or the directive.
    """
    statements: list[str] = []
    start = depth = 0
    quoted = False
    for index, character in enumerate(line):
        if character == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif character in "[({":
            depth += 1
        elif character in "])}":
            depth = max(depth - 1, 0)
        elif character == ";" and depth == 0:
            statements.append(line[start:index])
            start = index + 1
    statements.append(line[start:])
    return [statement.strip() for statement in statements if statement.strip()]


def _extract_flowchart_bare_tokens(fence_body: str) -> list[str]:
    """Return the single slashed or dotted tokens a flowchart displays unbracketed."""
    candidates: list[str] = []
    labelled: set[str] = set()
    header_seen = False
    for line in _lines_after_frontmatter(fence_body):
        if line.strip().startswith("%%"):
            continue
        for source in _flowchart_statements(line):
            if not header_seen:
                header_seen = True
                continue
            first_word = source.split()[0].lower()
            if first_word in _FLOWCHART_SKIP_WORDS:
                continue
            if first_word == "subgraph":
                title = source[len("subgraph") :].strip()
                # A quoted or bracketed title is label text, already read by
                # _MERMAID_LABEL_RE, and whatever precedes it is an id.
                if title and '"' not in title and "[" not in title:
                    candidates.append(title)
                continue
            statement = _QUOTED_STRING_RE.sub('""', source)
            for edge_label in _PIPE_EDGE_LABEL_RE.findall(statement):
                text = edge_label.strip()
                if text and text != '""':
                    candidates.append(text)
            statement = _PIPE_EDGE_LABEL_RE.sub(" ", statement)
            previous = None
            while previous != statement:
                previous = statement
                statement = _INNERMOST_BRACKET_RE.sub(_LABEL_MARKER, statement)
            for segment in _FLOWCHART_SPLIT_RE.split(statement):
                segment = _CLASS_SUFFIX_RE.sub("", segment.strip())
                if _LABEL_MARKER in segment:
                    labelled.add(segment.split(_LABEL_MARKER, 1)[0].strip().removesuffix("@"))
                elif '""' not in segment:
                    candidates.append(segment)
    # An id that receives a label anywhere displays the label, not the id.
    return [
        token
        for token in candidates
        if token
        and not any(char.isspace() for char in token)
        and ("/" in token or "." in token)
        and _NOT_IN_A_BARE_TOKEN.isdisjoint(token)
        and token not in labelled
    ]


def _extract_prose_backticks(outside_text: str) -> list[str]:
    """Extract back-ticked tokens from the guide's non-fenced text.

    ``outside_text`` already has EVERY fenced block removed (see
    ``_scan_fences``), not just mermaid ones: a ```python block's own
    delimiters would otherwise pair with back-ticks inside the code body and
    manufacture nonsense tokens that surface as advisories about text no
    prose author ever wrote. Citations are stripped here too, so a
    back-ticked-looking substring inside one is never counted as prose.
    """
    kept: list[str] = []
    position = 0
    for start, end, _, _ in _citation_matches(outside_text):
        kept.append(outside_text[position:start])
        position = end
    kept.append(outside_text[position:])
    return re.findall(r"`([^`]+)`", "".join(kept))


def _dedupe_sorted(items: list[str]) -> list[str]:
    return sorted(set(items))


@dataclass
class Claims:
    """Every checkable claim extracted from one guide.md's raw text.

    ``hard`` is the deduplicated, sorted union of ``citations`` +
    ``mermaid_refs`` -- the set Task 33's ``check`` validates. An unresolved
    entry is a hard failure unless it is carved out as advisory: a tool
    artifact or sentinel, a path under ``ignored_paths``, or a bare-word
    mermaid ref (see ``check``). ``prose_backticks`` is a separate,
    soft-only channel and never contributes to ``hard``. ``scan_fields`` holds
    the map fields that ``scan:`` comments cite, which ``check`` resolves
    against the map's keys instead.
    """

    citations: list[str] = field(default_factory=list)
    scan_fields: list[str] = field(default_factory=list)
    mermaid_refs: list[str] = field(default_factory=list)
    prose_backticks: list[str] = field(default_factory=list)
    hard: list[str] = field(default_factory=list)


def extract_claims(md: str) -> Claims:
    """Extract every checkable claim from ``md`` (a guide's raw Markdown text).

    Returns a :class:`Claims` with ``citations``, ``scan_fields``,
    ``mermaid_refs``, ``prose_backticks`` in first-seen order (not deduplicated -- a guide
    citing the same path twice is not an error at this stage), and ``hard``
    as the deduplicated, sorted union of ``citations`` + ``mermaid_refs``.
    See the module docstring for what each channel means and why prose
    backticks are kept separate.
    """
    mermaid_bodies, outside_text, citation_text = _scan_fences(md)
    citations, scan_fields = _extract_citations(citation_text)
    mermaid_refs = _extract_mermaid_refs(mermaid_bodies)
    prose_backticks = _extract_prose_backticks(outside_text)
    hard = _dedupe_sorted(citations + mermaid_refs)
    return Claims(
        citations=citations,
        scan_fields=scan_fields,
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
        for name in _dedupe_sorted(claims.scan_fields)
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
