"""The block structure of a guide's Markdown that every reader of it must agree on.

Three parts of the tool read a guide: the renderer draws it, the nav links to
its headings, and the oracle checks its citations and diagrams. They have to
agree on what is a comment, what is a fenced block and what is a heading. A
fence the renderer draws as a diagram but the oracle skips ships unchecked
diagram nodes; a heading the nav links to but the renderer does not draw is a
dead link. So all three walk the blocks ``split_blocks`` returns, and none of
them looks for these constructs on its own.

Only the constructs more than one reader needs are named here. Lists, tables,
paragraphs and the rest depend on the lines around them and belong to the
renderer alone; they arrive as ``Line`` blocks.

The rules, in the order they are tried on each line:

- An HTML comment block starts on a line whose first non-space text is
  ``<!--`` and runs to the first line that ends in ``-->``, or to the end of
  the text. It comes first, so a fence opener or a heading inside one is
  comment text.
- A fence opens on a line that is exactly three backticks at column 0, an
  info string with no whitespace in it, and optional trailing whitespace. It
  closes on a line of exactly three backticks and optional trailing
  whitespace, so a line with an info string never closes one and an opener
  inside an open fence is body text. A fence still open at the end of the
  text holds everything after its opener.
- A heading is one to four ``#`` at column 0, whitespace, and the text.
"""

from __future__ import annotations

import re
from typing import NamedTuple

ATX_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
FENCE_OPEN_RE = re.compile(r"^```(\S*)\s*$")
_FENCE_CLOSE_RE = re.compile(r"^```\s*$")
_COMMENT_BLOCK_START_RE = re.compile(r"^\s*<!--")
_COMMENT_BLOCK_END_RE = re.compile(r"-->\s*$")


class Comment(NamedTuple):
    """The lines of an HTML comment block, as written."""

    lines: list[str]


class Fence(NamedTuple):
    """A fenced block: its info string (``""`` if none) and the lines between its fences."""

    info: str
    body: str


class Heading(NamedTuple):
    line: str
    level: int
    text: str


class Line(NamedTuple):
    """Any other line, blank ones included."""

    line: str


Block = Comment | Fence | Heading | Line


def split_blocks(md: str) -> list[Block]:
    """The blocks of ``md`` in document order. See the module docstring for the rules."""
    lines = md.split("\n")
    total = len(lines)
    blocks: list[Block] = []
    index = 0
    while index < total:
        line = lines[index]
        index += 1

        if _COMMENT_BLOCK_START_RE.match(line):
            comment = [line]
            while not _COMMENT_BLOCK_END_RE.search(comment[-1]) and index < total:
                comment.append(lines[index])
                index += 1
            blocks.append(Comment(comment))
            continue

        fence = FENCE_OPEN_RE.match(line)
        if fence:
            body: list[str] = []
            while index < total and not _FENCE_CLOSE_RE.match(lines[index]):
                body.append(lines[index])
                index += 1
            index += 1  # the closing fence, if there is one
            blocks.append(Fence(fence.group(1), "\n".join(body)))
            continue

        heading = ATX_HEADING_RE.match(line)
        if heading:
            blocks.append(Heading(line, len(heading.group(1)), heading.group(2)))
        else:
            blocks.append(Line(line))
    return blocks


# One closed comment is "<!--" up to the first "-->" after it, which is where a
# browser ends it. Browsers also end a comment at "--!>", and end one that
# starts "<!-->" or "<!--->" at once; text after that point is live markup, so
# those forms are not closed comments. This is the rule of the regex
# <!--(?!-?>)(?:(?!--!?>).)*-->, done by scanning instead: that regex let every
# unclosed opener scan to the end of the text, so time grew with the square of
# a guide's size.
_COMMENT_OPENER = "<!--"
_COMMENT_TERMINATOR_RE = re.compile(r"--!?>")


def closed_comment_spans(text: str) -> list[tuple[int, int]]:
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


def split_trailing_comment(line: str) -> tuple[str, str] | None:
    """Split a line ending in a closed comment into ``(text, comment)``.

    E.g. "Some sentence. <!-- src: a.py -->". The renderer draws the text as
    prose and passes the comment through, so the oracle reads that comment as a
    real citation. The text part must contain at least one non-space character
    (a line that is only a comment is a ``Comment`` block), and only whitespace
    may follow the comment: a comment with prose after it does not split.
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
