"""Tests for ``repomapper.render.blocks.render_markdown`` (Task 29).

``render_markdown`` is a line-oriented state machine converting the block
subset of Markdown this project's guides use into HTML: headings,
paragraphs, unordered/ordered lists, fenced code blocks (generic and
``mermaid``), GitHub-style pipe tables, and blockquotes. Inline spans
within blocks (headings, paragraphs, list items, table cells, blockquotes)
are rendered via ``render_inline`` -- fenced code blocks are the deliberate
exception, since code-block content is literal.

The single most load-bearing property tested here is that raw HTML
comments (``<!-- ... -->``) pass through completely untouched: Milestone 8
(the oracle) puts ``<!-- src: ... -->`` / ``<!-- why: ... -->`` citations in
guide.md specifically so they survive into guide.html verbatim, and no
block-parsing rule may consume, escape, or otherwise mangle them.
"""

from __future__ import annotations

from repomapper.render.blocks import render_markdown


def test_h1_heading():
    assert render_markdown("# Title") == '<h1 id="title">Title</h1>'


def test_h2_through_h4_headings():
    assert render_markdown("## Two") == '<h2 id="two">Two</h2>'
    assert render_markdown("### Three") == '<h3 id="three">Three</h3>'
    assert render_markdown("#### Four") == '<h4 id="four">Four</h4>'


def test_heading_applies_inline_rendering():
    assert render_markdown("## Use `foo()` here") == (
        '<h2 id="use-foo-here">Use <code>foo()</code> here</h2>'
    )


def test_single_paragraph():
    assert render_markdown("Hello world.") == "<p>Hello world.</p>"


def test_consecutive_lines_join_into_one_paragraph():
    md = "Line one\nstill line one."
    assert render_markdown(md) == "<p>Line one\nstill line one.</p>"


def test_blank_line_separates_paragraphs():
    md = "Para one.\n\nPara two."
    result = render_markdown(md)
    assert result == "<p>Para one.</p>\n<p>Para two.</p>"


def test_paragraph_applies_inline_rendering():
    assert render_markdown("This is **bold** text.") == "<p>This is <strong>bold</strong> text.</p>"


def test_unordered_list():
    md = "- one\n- two\n- three"
    assert render_markdown(md) == "<ul>\n<li>one</li>\n<li>two</li>\n<li>three</li>\n</ul>"


def test_ordered_list():
    md = "1. one\n2. two"
    assert render_markdown(md) == "<ol>\n<li>one</li>\n<li>two</li>\n</ol>"


def test_list_item_applies_inline_rendering():
    md = "- use `foo()`"
    assert render_markdown(md) == "<ul>\n<li>use <code>foo()</code></li>\n</ul>"


def test_fenced_code_block_escapes_content():
    md = "```\n<script>alert(1)</script>\n```"
    assert render_markdown(md) == "<pre><code>&lt;script&gt;alert(1)&lt;/script&gt;</code></pre>"


def test_fenced_code_block_with_language_still_escapes_and_ignores_language_marker():
    md = "```python\nx = 1\n```"
    assert render_markdown(md) == "<pre><code>x = 1</code></pre>"


def test_fenced_code_block_not_run_through_inline_rendering():
    md = "```\n**not bold**\n```"
    assert render_markdown(md) == "<pre><code>**not bold**</code></pre>"


def test_mermaid_fence_passes_through_verbatim_unescaped():
    md = "```mermaid\nflowchart TD\n  A --> B\n```"
    assert render_markdown(md) == "<pre class=\"mermaid\">flowchart TD\n  A --> B</pre>"


def test_mermaid_fence_does_not_escape_special_characters():
    md = "```mermaid\nflowchart LR\n  A -->|\"a < b\"| B\n```"
    result = render_markdown(md)
    assert "&lt;" not in result
    assert "&gt;" not in result
    assert 'A -->|"a < b"| B' in result


def test_pipe_table():
    md = "| a | b |\n|---|---|\n| 1 | 2 |"
    expected = (
        "<table>\n"
        "<tr><th>a</th><th>b</th></tr>\n"
        "<tr><td>1</td><td>2</td></tr>\n"
        "</table>"
    )
    assert render_markdown(md) == expected


def test_pipe_table_multiple_data_rows():
    md = "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
    expected = (
        "<table>\n"
        "<tr><th>a</th><th>b</th></tr>\n"
        "<tr><td>1</td><td>2</td></tr>\n"
        "<tr><td>3</td><td>4</td></tr>\n"
        "</table>"
    )
    assert render_markdown(md) == expected


def test_table_cells_apply_inline_rendering():
    md = "| a | b |\n|---|---|\n| `x` | **y** |"
    expected = (
        "<table>\n"
        "<tr><th>a</th><th>b</th></tr>\n"
        "<tr><td><code>x</code></td><td><strong>y</strong></td></tr>\n"
        "</table>"
    )
    assert render_markdown(md) == expected


def test_blockquote():
    assert render_markdown("> quoted text") == "<blockquote>quoted text</blockquote>"


def test_blockquote_applies_inline_rendering():
    assert render_markdown("> use `foo()`") == "<blockquote>use <code>foo()</code></blockquote>"


def test_html_comment_survives_untouched():
    md = "<!-- src: a.py -->"
    assert render_markdown(md) == "<!-- src: a.py -->"


def test_html_comment_survives_among_other_blocks():
    md = "# Title\n\n<!-- src: a.py -->\n\nSome paragraph text."
    result = render_markdown(md)
    assert "<!-- src: a.py -->" in result
    assert result.count("<!-- src: a.py -->") == 1


def test_html_comment_not_escaped_or_split():
    # The comment contains characters (`:`, `.`) that must not be escaped,
    # and the whole comment must appear as one contiguous, verbatim string
    # -- not wrapped in a <p>, not HTML-escaped, not truncated.
    md = "<!-- why: this file matters because X < Y -->"
    result = render_markdown(md)
    assert md in result


def test_multiline_html_comment_survives():
    md = "<!--\nsrc: a.py\nwhy: reason\n-->"
    assert render_markdown(md) == md


def test_trailing_html_comment_splits_off_the_paragraph_text():
    # A citation appended to the end of a sentence used to render as visible
    # escaped junk inside the paragraph while the oracle happily extracted
    # it as a real citation -- the renderer and the oracle disagreeing about
    # what the guide says. The text joins the paragraph; the comment becomes
    # its own verbatim block, exactly as if it had been written on its own
    # line.
    md = "Text. <!-- src: a.py -->"
    assert render_markdown(md) == "<p>Text.</p>\n<!-- src: a.py -->"


def test_trailing_html_comment_split_keeps_surrounding_paragraph_lines():
    md = "First line.\nText. <!-- src: a.py -->\nAfter."
    result = render_markdown(md)
    assert result == "<p>First line.\nText.</p>\n<!-- src: a.py -->\n<p>After.</p>"


def test_html_comment_in_the_middle_of_a_line_is_left_escaped_in_the_paragraph():
    # Deliberately out of scope: only a COMPLETE comment at the very end of
    # a line is split off. A comment with prose after it stays inline and
    # escaped, as it always has -- splitting a line into three blocks would
    # reorder the author's sentence.
    md = "Text <!-- src: a.py --> more text"
    assert render_markdown(md) == "<p>Text &lt;!-- src: a.py --&gt; more text</p>"


def test_mixed_document():
    md = (
        "# Guide\n\n"
        "A paragraph with **bold** and `code`.\n\n"
        "- item one\n"
        "- item two\n\n"
        "<!-- src: a.py -->\n\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  A --> B\n"
        "```\n"
    )
    result = render_markdown(md)
    assert '<h1 id="guide">Guide</h1>' in result
    assert "<p>A paragraph with <strong>bold</strong> and <code>code</code>.</p>" in result
    assert "<ul>\n<li>item one</li>\n<li>item two</li>\n</ul>" in result
    assert "<!-- src: a.py -->" in result
    assert '<pre class="mermaid">flowchart TD\n  A --> B</pre>' in result
