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
says. Both therefore walk the blocks of ``repomapper.markdown_blocks``, which
is where the rules for fences and comment blocks are written down.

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

from repomapper.markdown_blocks import Comment, Fence, split_blocks, split_trailing_comment
from repomapper.oracle.mermaid import extract_mermaid_refs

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

# An inline code span (`token`). Stripped before citation scanning so a
# citation written as a prose EXAMPLE -- `<!-- src: x -->` -- is never
# mistaken for a real citation; see ``_extract_citations``. A span never
# crosses a line break: a lone backtick earlier in the guide would otherwise
# pair with one paragraphs later and swallow a real citation in between.
_INLINE_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")


def _scan_fences(md: str) -> tuple[list[str], str, str]:
    """Sort ``md``'s blocks into what each extraction channel reads.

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

    Neither ``_extract_citations`` nor ``_extract_prose_backticks`` may ever
    see fenced-code content: a citation written as a code example is not a
    citation, and a code fence's own delimiters otherwise pair with back-ticks
    in the code body to manufacture nonsense prose tokens.
    """
    mermaid_bodies: list[str] = []
    outside_lines: list[str] = []
    citation_lines: list[str] = []
    for block in split_blocks(md):
        if isinstance(block, Fence):
            if block.info == "mermaid":
                mermaid_bodies.append(block.body)
        elif isinstance(block, Comment):
            outside_lines.extend(block.lines)
            citation_lines.extend(block.lines)
        else:
            outside_lines.append(block.line)
            citation_lines.append(_without_prose_code_spans(block.line))
    return mermaid_bodies, "\n".join(outside_lines), "\n".join(citation_lines)


def _without_prose_code_spans(line: str) -> str:
    """``line`` with its inline code spans removed, except inside a trailing comment."""
    trailing = split_trailing_comment(line)
    if trailing is None:
        return _INLINE_CODE_SPAN_RE.sub("", line)
    text, comment = trailing
    return _INLINE_CODE_SPAN_RE.sub("", text) + " " + comment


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
    mermaid_refs = extract_mermaid_refs(mermaid_bodies)
    prose_backticks = _extract_prose_backticks(outside_text)
    hard = sorted(set(citations + mermaid_refs))
    return Claims(
        citations=citations,
        scan_fields=scan_fields,
        mermaid_refs=mermaid_refs,
        prose_backticks=prose_backticks,
        hard=hard,
    )
