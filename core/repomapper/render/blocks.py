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
  the same kind (bullet vs. numbered) forms one list; switching kind at one
  level closes that level's list and opens the other kind. An ordered list
  whose first number is not 1 gets ``<ol start="N">`` (later numbers are
  ignored, as browsers do), so a numbered list split by a citation comment
  after each step keeps counting.
  Nesting: an item line may be indented with spaces (not tabs). An item
  indented at least 2 columns more than the item above opens a nested list
  inside that item, rendered after the item's own text; an item back at an
  earlier level's indentation closes the deeper lists; one indented less than
  the first level belongs to the first level.
  Continuation: a non-item line indented by at least 2 spaces directly under
  an item (or under another continuation) joins that item's text with
  ``\\n``, like paragraph lines. A blank line or an unindented line ends the
  whole list. Indented fences, comments, tables, headings and lines ending in
  a comment are not list content: they render as they would without the list
  (a comment closes it; the rest become paragraph text).
* Thematic breaks: a line of three or more ``-`` with no indentation and only
  trailing spaces or tabs -> ``<hr>``, ending any open paragraph or list.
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
  is rendered via ``render_inline``. A pipe inside a code span, or written as
  ``\\|``, does not split a cell; outside a code span ``\\|`` shows as ``|``.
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
  ``_closed_comment_spans``). Anything else on the lines a comment block
  covers is rendered as an escaped paragraph, because raw it would be live
  markup.

Blank lines separate blocks but never appear in the output themselves.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from repomapper.render.markdown import render_inline, slugify

_ATX_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
# Only spaces count as list indentation; a tab-indented line keeps rendering as
# paragraph text, as it did before nesting existed.
_UNORDERED_LIST_ITEM_RE = re.compile(r"^( *)-\s+(.*)$")
_ORDERED_LIST_ITEM_RE = re.compile(r"^( *)(\d+)\.\s+(.*)$")
_THEMATIC_BREAK_RE = re.compile(r"^-{3,}[ \t]*$")
# Same pairing rule as render_inline's code spans, so a table cell is split
# exactly where render_inline will not see a code span.
_CODE_SPAN_RE = re.compile(r"`[^`]*`")
_FENCE_OPEN_RE = re.compile(r"^```(\S*)\s*$")
_FENCE_CLOSE_RE = re.compile(r"^```\s*$")
_TABLE_ROW_RE = re.compile(r"^\|(.+)\|\s*$")
_TABLE_SEPARATOR_CELL_RE = re.compile(r"^:?-+:?$")
_BLOCKQUOTE_RE = re.compile(r"^>\s?(.*)$")
_HTML_COMMENT_START_RE = re.compile(r"^\s*<!--")
_HTML_COMMENT_END_RE = re.compile(r"-->\s*$")

# One closed comment is "<!--" up to the first "-->" after it, which is where a
# browser ends it. Browsers also end a comment at "--!>", and end one that
# starts "<!-->" or "<!--->" at once; text after that point is live markup, so
# those forms are not closed comments. This is the rule of the regex
# <!--(?!-?>)(?:(?!--!?>).)*-->, done by scanning instead: that regex let every
# unclosed opener scan to the end of the text, so time grew with the square of
# a guide's size.
_COMMENT_OPENER = "<!--"
_COMMENT_TERMINATOR_RE = re.compile(r"--!?>")


def _closed_comment_spans(text: str) -> list[tuple[int, int]]:
    """The ``(start, end)`` of every closed comment in ``text``, left to right."""
    spans: list[tuple[int, int]] = []
    position = 0
    while True:
        start = text.find(_COMMENT_OPENER, position)
        if start == -1:
            return spans
        content_start = start + len(_COMMENT_OPENER)
        if text.startswith((">", "->"), content_start):
            position = start + 1
            continue
        terminator = _COMMENT_TERMINATOR_RE.search(text, content_start)
        if terminator is None:
            # Any later opener would need a terminator after this one's.
            return spans
        if terminator.group() == "-->":
            spans.append((start, terminator.end()))
            position = terminator.end()
        else:
            # "--!>" ends every opener whose content starts at or before it. An
            # opener starting up to three characters before it ("<!---!>") has
            # its content start after it, so it can still be closed later.
            position = terminator.start() - 3


def _split_trailing_comment(line: str) -> tuple[str, str] | None:
    """Split a line ending in a closed comment into ``(text, comment)``.

    E.g. "Some sentence. <!-- src: a.py -->". The text part must contain at
    least one non-space character (a line that is only a comment is already
    handled by _HTML_COMMENT_START_RE, which takes priority), and only
    whitespace may follow the comment -- a comment with prose after it
    deliberately does not split; see render_markdown.
    """
    stripped = line.rstrip()
    if not stripped.endswith("-->"):
        return None
    # Only the rightmost opener needs checking: an earlier opener's content
    # would contain whatever made the rightmost one fail.
    start = stripped.rfind(_COMMENT_OPENER, 0, len(stripped) - 3)
    if start == -1:
        return None
    content_start = start + len(_COMMENT_OPENER)
    if stripped.startswith((">", "->"), content_start):
        return None
    terminator = _COMMENT_TERMINATOR_RE.search(stripped, content_start)
    if terminator is None or terminator.start() != len(stripped) - 3:
        return None
    text = stripped[:start].rstrip()
    if not text:
        return None
    return text, stripped[start:]


def _split_table_row(line: str) -> list[str]:
    """Split a ``| a | b |``-style row into raw (untrimmed-of-markup) cells.

    A pipe inside a code span or written as ``\\|`` does not split. Outside a
    code span ``\\|`` becomes ``|``; inside one the text stays as written.
    """
    inner = line.strip()[1:-1]  # drop the leading/trailing "|"
    in_code = [False] * len(inner)
    for span in _CODE_SPAN_RE.finditer(inner):
        in_code[span.start() : span.end()] = [True] * (span.end() - span.start())
    cells: list[str] = []
    current: list[str] = []
    position = 0
    while position < len(inner):
        char = inner[position]
        if not in_code[position]:
            if char == "\\" and position + 1 < len(inner) and inner[position + 1] == "|":
                current.append("|")
                position += 2
                continue
            if char == "|":
                cells.append("".join(current).strip())
                current = []
                position += 1
                continue
        current.append(char)
        position += 1
    cells.append("".join(current).strip())
    return cells


def _is_table_separator_row(line: str) -> bool:
    match = _TABLE_ROW_RE.match(line)
    if not match:
        return False
    cells = _split_table_row(line)
    return len(cells) > 0 and all(_TABLE_SEPARATOR_CELL_RE.match(cell) for cell in cells)


@dataclass
class _ListItem:
    lines: list[str]
    children: list[_List] = field(default_factory=list)


@dataclass
class _List:
    kind: str  # "ul" or "ol"
    start: str  # ASCII digits, no leading zeros; only used for "ol"
    indent: int
    items: list[_ListItem] = field(default_factory=list)


def _list_start(digits: str) -> str:
    """The digits of an ordered item's number as plain ASCII, as int() would read them.

    Done per character because int() refuses more than 4300 digits, and ``\\d``
    also matches non-ASCII digits that must not reach the attribute as written.
    """
    return "".join(str(int(char)) for char in digits).lstrip("0") or "0"


def _render_list(lst: _List) -> str:
    items = "\n".join(_render_list_item(item) for item in lst.items)
    open_tag = f'ol start="{lst.start}"' if lst.kind == "ol" and lst.start != "1" else lst.kind
    return f"<{open_tag}>\n{items}\n</{lst.kind}>"


def _render_list_item(item: _ListItem) -> str:
    text = render_inline("\n".join(item.lines))
    if not item.children:
        return f"<li>{text}</li>"
    children = "\n".join(_render_list(child) for child in item.children)
    return f"<li>{text}\n{children}\n</li>"


def _is_list_continuation(line: str) -> bool:
    """Whether ``line`` continues the open list item rather than ending the list.

    Indented fences, headings, table rows and trailing comments are left out so
    they keep the rendering they had before continuation lines existed.
    """
    if len(line) - len(line.lstrip(" ")) < 2:
        return False
    stripped = line.strip()
    return not (
        _FENCE_OPEN_RE.match(stripped)
        or _ATX_HEADING_RE.match(stripped)
        or _TABLE_ROW_RE.match(stripped)
        or _split_trailing_comment(line)
    )


def _render_comment_block(text: str) -> list[str]:
    """Pass the closed comments in ``text`` through and escape everything else."""
    blocks: list[str] = []

    def _append_escaped(rest: str) -> None:
        if rest.strip():
            blocks.append(f"<p>{render_inline(rest.strip())}</p>")

    position = 0
    for start, end in _closed_comment_spans(text):
        _append_escaped(text[position:start])
        blocks.append(text[start:end])
        position = end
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
    # Open lists from the outermost (index 0) to the one holding the latest item.
    list_stack: list[_List] = []

    def _flush_paragraph() -> None:
        if paragraph_buffer:
            joined = "\n".join(paragraph_buffer)
            output.append(f"<p>{render_inline(joined)}</p>")
            paragraph_buffer.clear()

    def _flush_list() -> None:
        if list_stack:
            output.append(_render_list(list_stack[0]))
            list_stack.clear()

    def _open_nested_list(new_list: _List) -> None:
        list_stack[-1].items[-1].children.append(new_list)
        list_stack.append(new_list)

    def _add_list_item(indent: int, kind: str, start: str, text: str) -> None:
        # Close every level deeper than this item; an item shallower than the
        # first level still belongs to the first level.
        while len(list_stack) > 1 and indent < list_stack[-1].indent:
            list_stack.pop()
        if not list_stack:
            list_stack.append(_List(kind, start, indent))
        elif indent >= list_stack[-1].indent + 2:
            _open_nested_list(_List(kind, start, indent))
        elif list_stack[-1].kind != kind:
            # Switching kind closes this level's list and opens the other kind.
            level_indent = list_stack[-1].indent
            if len(list_stack) == 1:
                _flush_list()
                list_stack.append(_List(kind, start, level_indent))
            else:
                list_stack.pop()
                _open_nested_list(_List(kind, start, level_indent))
        list_stack[-1].items.append(_ListItem([text]))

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

        if _THEMATIC_BREAK_RE.match(line):
            _flush_open_blocks()
            output.append("<hr>")
            index += 1
            continue

        unordered_match = _UNORDERED_LIST_ITEM_RE.match(line)
        if unordered_match:
            _flush_paragraph()
            _add_list_item(len(unordered_match.group(1)), "ul", "1", unordered_match.group(2))
            index += 1
            continue

        ordered_match = _ORDERED_LIST_ITEM_RE.match(line)
        if ordered_match:
            _flush_paragraph()
            start = _list_start(ordered_match.group(2))
            _add_list_item(len(ordered_match.group(1)), "ol", start, ordered_match.group(3))
            index += 1
            continue

        # A list is open only while every line since its first item was an
        # item or a continuation, since anything else closes it.
        if list_stack and _is_list_continuation(line):
            list_stack[-1].items[-1].lines.append(line.strip())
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
        trailing_comment = _split_trailing_comment(line)
        if trailing_comment:
            _flush_list()
            paragraph_buffer.append(trailing_comment[0])
            _flush_paragraph()
            output.append(trailing_comment[1])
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
