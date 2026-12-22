"""Block-level Markdown -> HTML (Task 29).

``render_markdown`` is a line-oriented state machine: it walks ``md`` one
line at a time, tracking whether it is currently inside a fence (and if so,
which kind -- generic code vs. ``mermaid``) or a paragraph run, and decides
what to do with each line by a mix of current state and one-line lookahead
(e.g. a pipe-table's header row is only recognized as a table once the very
next line confirms it is a ``|---|---|`` separator).

Recognized block types, each producing one HTML element:

* ATX headings ``#`` through ``####`` -> ``<h1>``..``<h4>`` (``#####`` and
  deeper are intentionally out of scope -- this project's guides do not use
  them). Heading text is run through ``render_inline`` and also given an
  ``id="..."`` attribute via ``slugify`` so ``build_nav``'s anchors resolve
  (see ``repomapper.render.markdown`` for why both share one function).
* Paragraphs: consecutive non-blank lines that are not the start of any
  other block type are accumulated and joined with ``\\n`` inside one
  ``<p>``, rendered via ``render_inline``.
* Unordered lists (``- item``) -> ``<ul><li>...</li></ul>``; ordered lists
  (``1. item``, `` any digits `` before the ``.``) -> ``<ol><li>...</li></ol>``.
  Each item's text is rendered via ``render_inline``. A run of list lines of
  the same kind (bullet vs. numbered) forms one list; switching kind or
  leaving list syntax closes the current list.
* Fenced code blocks (```` ``` ````...```` ``` ````, with an optional
  language tag on the opening fence, e.g. ```` ```python ````) ->
  ``<pre><code>...</code></pre>`` with content HTML-escaped but *not* run
  through ``render_inline`` -- code-block content is literal text, not
  Markdown.
* A fence opened with ```` ```mermaid ```` -> ``<pre class="mermaid">...</pre>``,
  with its content HTML-escaped in the same way. Diagram text can come from a
  scanned repository, so raw markup in it would run in the reader's browser.
  Escaping does not change the diagram: mermaid.js decodes the element's source
  once before it parses it, so ``-->`` and ``<br/>`` arrive as written.
* GitHub-style pipe tables: a header row (``| a | b |``) immediately
  followed by a separator row (``|---|---|``, dashes/colons only) starts a
  table; every following ``| ... |`` line is a data row, until a
  non-table line ends it. -> ``<table>`` with one ``<tr><th>...</th></tr>``
  for the header and one ``<tr><td>...</td></tr>`` per data row. Cell text
  is rendered via ``render_inline``.
* Blockquotes (``> text``) -> ``<blockquote>text</blockquote>``, text
  rendered via ``render_inline``. (Single-line only -- this project's
  guides do not need multi-line blockquote merging.)
* HTML comments (``<!-- ... -->``, single-line or spanning multiple lines)
  are recognized *before* every other rule and each comment is passed
  through byte-for-byte on its own output line. This is deliberate
  and load-bearing: Milestone 8 (the oracle) emits ``<!-- src: ... -->`` /
  ``<!-- why: ... -->`` citation comments into guide.md specifically so
  they survive into guide.html unmodified, and no other block rule (in
  particular, paragraph accumulation) is allowed to swallow, escape, wrap,
  or otherwise touch them. A comment is treated as its own block: it never
  merges into a surrounding paragraph even if adjacent lines have no blank
  line between them. A paragraph line that ENDS with a complete single-line
  comment is split at that boundary -- the text joins the paragraph, the
  comment becomes its own block -- so a citation appended to the end of a
  sentence renders the same way as one written on its own line, instead of
  as visible escaped junk that the oracle nonetheless reads as a real
  citation. A comment with prose after it on the same line is deliberately
  left alone (inline and escaped): splitting a line into three blocks would
  reorder the author's sentence.
  Only what a browser also reads as one closed comment is passed through (see
  ``_CLOSED_HTML_COMMENT_RE``). Anything else on the lines a comment block
  covers is rendered as an escaped paragraph, because raw it would be live
  markup.

Blank lines separate blocks but never appear in the output themselves.
"""

from __future__ import annotations

import re

from repomapper.render.markdown import render_inline, slugify

_ATX_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_UNORDERED_LIST_ITEM_RE = re.compile(r"^-\s+(.*)$")
_ORDERED_LIST_ITEM_RE = re.compile(r"^\d+\.\s+(.*)$")
_FENCE_OPEN_RE = re.compile(r"^```(\S*)\s*$")
_FENCE_CLOSE_RE = re.compile(r"^```\s*$")
_TABLE_ROW_RE = re.compile(r"^\|(.+)\|\s*$")
_TABLE_SEPARATOR_CELL_RE = re.compile(r"^:?-+:?$")
_BLOCKQUOTE_RE = re.compile(r"^>\s?(.*)$")
_HTML_COMMENT_START_RE = re.compile(r"^\s*<!--")
_HTML_COMMENT_END_RE = re.compile(r"-->\s*$")

# One comment that a browser ends exactly where this pattern does. Browsers also
# end a comment at "--!>", and end one that starts "<!-->" or "<!--->" at once;
# text after that point is live markup, so those forms do not match.
_CLOSED_HTML_COMMENT = r"<!--(?!-?>)(?:(?!--!?>).)*-->"
_CLOSED_HTML_COMMENT_RE = re.compile(_CLOSED_HTML_COMMENT, re.DOTALL)

# A paragraph line ending in a COMPLETE, single-line HTML comment, e.g.
# "Some sentence. <!-- src: a.py -->". The text part must contain at least
# one non-space character (a line that is only a comment is already handled
# by _HTML_COMMENT_START_RE, which takes priority). _CLOSED_HTML_COMMENT keeps
# the match to one complete comment, and the trailing "\s*$" anchors it to the end of the
# line -- a comment with prose after it deliberately does not match; see
# render_markdown.
_TRAILING_HTML_COMMENT_RE = re.compile(r"^(?P<text>.*\S)\s*(?P<comment>" + _CLOSED_HTML_COMMENT + r")\s*$")


def _split_table_row(line: str) -> list[str]:
    """Split a ``| a | b |``-style row into raw (untrimmed-of-markup) cells."""
    inner = line.strip()[1:-1]  # drop the leading/trailing "|"
    return [cell.strip() for cell in inner.split("|")]


def _is_table_separator_row(line: str) -> bool:
    match = _TABLE_ROW_RE.match(line)
    if not match:
        return False
    cells = _split_table_row(line)
    return len(cells) > 0 and all(_TABLE_SEPARATOR_CELL_RE.match(cell) for cell in cells)


def _render_comment_block(text: str) -> list[str]:
    """Pass the closed comments in ``text`` through and escape everything else."""
    blocks: list[str] = []

    def _append_escaped(rest: str) -> None:
        if rest.strip():
            blocks.append(f"<p>{render_inline(rest.strip())}</p>")

    position = 0
    for match in _CLOSED_HTML_COMMENT_RE.finditer(text):
        _append_escaped(text[position : match.start()])
        blocks.append(match.group())
        position = match.end()
    _append_escaped(text[position:])
    return blocks


def render_markdown(md: str) -> str:
    """Render the block-Markdown subset in ``md`` to an HTML string.

    See the module docstring for the recognized block types and the exact
    rules governing each (especially HTML comments, which are the only author
    text that reaches the output unescaped).
    """
    lines = md.split("\n")
    output: list[str] = []

    paragraph_buffer: list[str] = []
    list_buffer: list[str] = []
    list_kind: str | None = None  # "ul" or "ol"

    def _flush_paragraph() -> None:
        if paragraph_buffer:
            joined = "\n".join(paragraph_buffer)
            output.append(f"<p>{render_inline(joined)}</p>")
            paragraph_buffer.clear()

    def _flush_list() -> None:
        nonlocal list_kind
        if list_buffer:
            items = "\n".join(f"<li>{render_inline(item)}</li>" for item in list_buffer)
            output.append(f"<{list_kind}>\n{items}\n</{list_kind}>")
            list_buffer.clear()
            list_kind = None

    def _flush_open_blocks() -> None:
        _flush_paragraph()
        _flush_list()

    index = 0
    total = len(lines)
    while index < total:
        line = lines[index]

        # HTML comments take priority over every other rule and are never
        # merged into a paragraph. A comment may open and close on the same
        # line, or span multiple lines. The oracle's _scan_fences collects
        # the same lines, so change this loop only together with that one.
        if _HTML_COMMENT_START_RE.match(line):
            _flush_open_blocks()
            comment_lines = [line]
            while not _HTML_COMMENT_END_RE.search(comment_lines[-1]) and index + 1 < total:
                index += 1
                comment_lines.append(lines[index])
            output.extend(_render_comment_block("\n".join(comment_lines)))
            index += 1
            continue

        if line.strip() == "":
            _flush_open_blocks()
            index += 1
            continue

        heading_match = _ATX_HEADING_RE.match(line)
        if heading_match:
            _flush_open_blocks()
            level = len(heading_match.group(1))
            text = heading_match.group(2)
            slug = slugify(text)
            output.append(f'<h{level} id="{slug}">{render_inline(text)}</h{level}>')
            index += 1
            continue

        fence_open_match = _FENCE_OPEN_RE.match(line)
        if fence_open_match:
            _flush_open_blocks()
            language = fence_open_match.group(1)
            fence_lines: list[str] = []
            index += 1
            while index < total and not _FENCE_CLOSE_RE.match(lines[index]):
                fence_lines.append(lines[index])
                index += 1
            # Consume the closing fence line, if present (an unterminated
            # fence at EOF still renders everything collected so far).
            if index < total:
                index += 1
            content = _escape_code_block("\n".join(fence_lines))
            if language == "mermaid":
                output.append(f'<pre class="mermaid">{content}</pre>')
            else:
                output.append(f"<pre><code>{content}</code></pre>")
            continue

        unordered_match = _UNORDERED_LIST_ITEM_RE.match(line)
        if unordered_match:
            if list_kind == "ol":
                _flush_list()
            _flush_paragraph()
            list_kind = "ul"
            list_buffer.append(unordered_match.group(1))
            index += 1
            continue

        ordered_match = _ORDERED_LIST_ITEM_RE.match(line)
        if ordered_match:
            if list_kind == "ul":
                _flush_list()
            _flush_paragraph()
            list_kind = "ol"
            list_buffer.append(ordered_match.group(1))
            index += 1
            continue

        if _TABLE_ROW_RE.match(line) and index + 1 < total and _is_table_separator_row(lines[index + 1]):
            _flush_open_blocks()
            header_cells = _split_table_row(line)
            row_html = ["<table>"]
            header_html = "".join(f"<th>{render_inline(cell)}</th>" for cell in header_cells)
            row_html.append(f"<tr>{header_html}</tr>")
            index += 2  # skip header row + separator row
            while index < total and _TABLE_ROW_RE.match(lines[index]):
                data_cells = _split_table_row(lines[index])
                data_html = "".join(f"<td>{render_inline(cell)}</td>" for cell in data_cells)
                row_html.append(f"<tr>{data_html}</tr>")
                index += 1
            row_html.append("</table>")
            output.append("\n".join(row_html))
            continue

        blockquote_match = _BLOCKQUOTE_RE.match(line)
        if blockquote_match:
            _flush_open_blocks()
            output.append(f"<blockquote>{render_inline(blockquote_match.group(1))}</blockquote>")
            index += 1
            continue

        # A line ending in a complete HTML comment is split: the text joins
        # the paragraph, the comment becomes its own verbatim block. Without
        # this, "Some sentence. <!-- src: a.py -->" rendered the citation as
        # visible escaped junk inside the paragraph while the oracle read it
        # as a perfectly good citation -- the renderer and the oracle
        # disagreeing about what the guide says. Only this one case is
        # handled; a comment with prose after it stays inline and escaped,
        # since splitting a line into three blocks would reorder the
        # author's sentence.
        trailing_comment_match = _TRAILING_HTML_COMMENT_RE.match(line)
        if trailing_comment_match:
            _flush_list()
            paragraph_buffer.append(trailing_comment_match.group("text"))
            _flush_paragraph()
            output.append(trailing_comment_match.group("comment"))
            index += 1
            continue

        # Default: accumulate into the current paragraph.
        _flush_list()
        paragraph_buffer.append(line)
        index += 1

    _flush_open_blocks()
    return "\n".join(output)


def _escape_code_block(text: str) -> str:
    """HTML-escape literal code-block content (no Markdown span processing)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
