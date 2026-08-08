"""Inline Markdown spans -> HTML (Task 28), plus the shared ``slugify`` helper.

This module renders the small subset of inline Markdown this project's
guides use: code spans, **bold**, *italic*, and [text](url) links. It does
not touch block-level constructs (headings, paragraphs, lists, fences,
tables) -- see ``repomapper.render.blocks`` for those; ``render_markdown``
there calls back into ``render_inline`` for the text inside each block.

It also defines ``slugify``, used by both ``repomapper.render.blocks``
(to give ``<h2>``/``<h3>`` elements a matching ``id="..."``) and
``repomapper.render.nav`` (to build the ``href="#..."`` anchors that must
target those same ids). ``slugify`` lives here -- the lowest-level module
in this package, with no dependency on either of those -- specifically so
both can import it without a circular import, and so there is exactly one
place the slugging scheme is defined; the anchors and heading ids can never
drift out of sync because they are the same function call.

Precedence order (this is the one thing to get right in a hand-rolled
inline-markdown renderer, and the classic source of subtle bugs):

  1. HTML-escape the raw text (``&`` -> ``&amp;``, ``<`` -> ``&lt;``,
     ``>`` -> ``&gt;``) so nothing downstream can inject markup.
  2. Extract code spans (`` `...` ``) and replace each with an opaque
     placeholder token, stashing the already-escaped span content on the
     side. This must happen immediately after escaping and *before* any
     other span type is processed, for two reasons: (a) code-span content
     must never be re-interpreted as bold/italic/link syntax (e.g. the
     backticks in "``**not bold**``" must not later get bold-ified), and
     (b) a literal ``*`` or ``_`` inside a code span must not confuse the
     bold/italic regexes that come next.
  3. Bold (``**text**``) before italic (``*text*``). Matching bold first
     consumes both ``*`` characters of each ``**`` pair as a unit, so the
     italic regex run afterward never sees a lone ``*`` left over from a
     ``**...**`` span and mis-nests an ``<em>`` inside it (or splits
     ``**bold**`` into ``*<em>bold</em>*``).
  4. Links (``[text](url)``) last, since link text itself may contain bold
     or italic markup that should already have been rendered to HTML by
     the time the link wrapper is applied (link *text* becomes inline
     HTML; the URL is used as-is inside the ``href`` attribute).
  5. Restore the code-span placeholders with their (already-escaped, HTML
     text-node-safe) content wrapped in ``<code>...</code>``.

Restoring code spans last (rather than first) matters because bold/italic/
link regexes must not see the placeholder tokens and accidentally match
across a placeholder boundary in a way that produces nested tags inside
``<code>`` -- placeholders are opaque, delimiter-free tokens specifically
so no later regex can match into or through them.
"""

from __future__ import annotations

import re
import uuid

_CODE_SPAN_RE = re.compile(r"`([^`]*)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"\*(.+?)\*")
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")

# Delimiter-free placeholder prefix/suffix. A random UUID per render call
# (see render_inline) keeps this from ever colliding with content that
# happens to already contain the literal string "CODE_SPAN_PLACEHOLDER".
_PLACEHOLDER_TEMPLATE = "\x00CODE_SPAN_{token}_{index}\x00"


def _escape_html(text: str) -> str:
    """Escape ``&``, ``<``, ``>`` for safe inclusion in HTML text/attributes.

    Order matters: ``&`` must be escaped first, otherwise the ``&`` inserted
    by escaping ``<``/``>`` would itself get re-escaped into ``&amp;amp;``.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_inline(text: str) -> str:
    """Render inline Markdown spans in ``text`` to HTML.

    See the module docstring for the exact precedence order and why it is
    ordered that way. Safe to call on plain text with no Markdown syntax at
    all (returns the HTML-escaped text unchanged).
    """
    escaped = _escape_html(text)

    # Protect code-span content from every later substitution by pulling it
    # out into a side table keyed by a delimiter-free placeholder token.
    code_spans: list[str] = []
    token = uuid.uuid4().hex

    def _stash_code_span(match: re.Match[str]) -> str:
        index = len(code_spans)
        code_spans.append(match.group(1))
        return _PLACEHOLDER_TEMPLATE.format(token=token, index=index)

    protected = _CODE_SPAN_RE.sub(_stash_code_span, escaped)

    bolded = _BOLD_RE.sub(r"<strong>\1</strong>", protected)
    italicized = _ITALIC_RE.sub(r"<em>\1</em>", bolded)
    linked = _LINK_RE.sub(r'<a href="\2">\1</a>', italicized)

    def _restore_code_span(match: re.Match[str]) -> str:
        index = int(match.group("index"))
        return f"<code>{code_spans[index]}</code>"

    placeholder_re = re.compile(
        re.escape("\x00CODE_SPAN_" + token + "_") + r"(?P<index>\d+)" + re.escape("\x00")
    )
    return placeholder_re.sub(_restore_code_span, linked)


_MD_SPAN_MARKERS_RE = re.compile(r"[`*_\[\]()]")
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_NON_ALNUM_RUN_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    """Turn heading text into a URL-safe, lowercase-hyphenated slug.

    Used for both the ``id`` attribute ``render_markdown`` puts on ``<h2>``/
    ``<h3>`` elements and the ``href="#..."`` anchors ``build_nav`` emits --
    calling this same function from both call sites is what keeps them from
    ever drifting apart (see the module docstring).

    Steps: strip any HTML tags and Markdown span markers (backticks,
    asterisks, underscores, link brackets/parens) from the raw heading text
    first -- a slug should read as plain words, not carry literal markup
    characters -- then lowercase, then collapse every run of one-or-more
    non-alphanumeric characters into a single ``-``, then strip any leading
    or trailing ``-``.
    """
    without_tags = _HTML_TAG_RE.sub("", text)
    without_markers = _MD_SPAN_MARKERS_RE.sub("", without_tags)
    lowered = without_markers.lower()
    hyphenated = _NON_ALNUM_RUN_RE.sub("-", lowered)
    return hyphenated.strip("-")
