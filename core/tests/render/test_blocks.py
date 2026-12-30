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

import random
import re
import time

from repomapper.markdown_blocks import closed_comment_spans, split_trailing_comment
from repomapper.render.blocks import render_markdown


def test_h1_heading():
    assert render_markdown("# Title") == '<h1 id="title">Title</h1>'


def test_h2_through_h4_headings():
    assert render_markdown("## Two") == '<h2 id="two">Two</h2>'
    assert render_markdown("### Three") == '<h3 id="three">Three</h3>'
    assert render_markdown("#### Four") == '<h4 id="four">Four</h4>'


def test_heading_applies_inline_rendering():
    assert render_markdown("## Use `foo()` here") == ('<h2 id="use-foo-here">Use <code>foo()</code> here</h2>')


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


def test_mermaid_fence_is_escaped_inside_its_own_element():
    md = "```mermaid\nflowchart TD\n  A --> B\n```"
    assert render_markdown(md) == '<pre class="mermaid">flowchart TD\n  A --&gt; B</pre>'


def test_mermaid_fence_escapes_special_characters_and_keeps_quotes():
    md = '```mermaid\nflowchart LR\n  A -->|"a < b"| B\n```'
    result = render_markdown(md)
    assert 'A --&gt;|"a &lt; b"| B' in result


def test_pipe_table():
    md = "| a | b |\n|---|---|\n| 1 | 2 |"
    expected = "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td>1</td><td>2</td></tr>\n</table>"
    assert render_markdown(md) == expected


def test_pipe_table_multiple_data_rows():
    md = "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
    expected = (
        "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td>1</td><td>2</td></tr>\n<tr><td>3</td><td>4</td></tr>\n</table>"
    )
    assert render_markdown(md) == expected


def test_table_cells_apply_inline_rendering():
    md = "| a | b |\n|---|---|\n| `x` | **y** |"
    expected = (
        "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td><code>x</code></td><td><strong>y</strong></td></tr>\n</table>"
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
    assert '<pre class="mermaid">flowchart TD\n  A --&gt; B</pre>' in result


# --- Ordered list start -------------------------------------------------------


def test_ordered_list_keeps_the_first_items_number_as_its_start():
    assert render_markdown("5. five\n6. six") == '<ol start="5">\n<li>five</li>\n<li>six</li>\n</ol>'


def test_ordered_list_ignores_the_numbers_after_the_first_item():
    assert render_markdown("3. a\n9. b\n1. c") == '<ol start="3">\n<li>a</li>\n<li>b</li>\n<li>c</li>\n</ol>'


def test_ordered_list_start_is_written_as_plain_digits():
    assert render_markdown("007. x") == '<ol start="7">\n<li>x</li>\n</ol>'


def test_ordered_list_with_a_very_long_number_still_renders():
    # int() refuses more than 4300 digits by default; the start must not crash the render.
    digits = "9" * 5000
    assert render_markdown(f"{digits}. x") == f'<ol start="{digits}">\n<li>x</li>\n</ol>'


def test_numbered_steps_each_followed_by_a_citation_keep_their_numbers():
    md = "1. one\n<!-- src: x.py -->\n2. two\n<!-- src: x.py -->\n3. three\n<!-- src: x.py -->"
    assert render_markdown(md) == (
        "<ol>\n<li>one</li>\n</ol>\n<!-- src: x.py -->\n"
        '<ol start="2">\n<li>two</li>\n</ol>\n<!-- src: x.py -->\n'
        '<ol start="3">\n<li>three</li>\n</ol>\n<!-- src: x.py -->'
    )


def test_markup_in_an_ordered_list_with_a_start_is_escaped():
    assert render_markdown('5. <script>alert(1)</script> "q"') == (
        '<ol start="5">\n<li>&lt;script&gt;alert(1)&lt;/script&gt; "q"</li>\n</ol>'
    )


# --- Thematic break -----------------------------------------------------------


def test_three_hyphens_between_paragraphs_render_a_rule():
    assert render_markdown("a\n\n---\n\nb") == "<p>a</p>\n<hr>\n<p>b</p>"


def test_three_hyphens_directly_after_a_paragraph_line_end_the_paragraph():
    assert render_markdown("a\n---\nb") == "<p>a</p>\n<hr>\n<p>b</p>"


def test_four_hyphens_render_a_rule():
    assert render_markdown("----") == "<hr>"


def test_three_hyphens_with_trailing_space_render_a_rule():
    assert render_markdown("--- ") == "<hr>"
    assert render_markdown("---\t") == "<hr>"


def test_two_hyphens_stay_a_paragraph():
    assert render_markdown("--") == "<p>--</p>"


def test_indented_hyphens_are_not_a_rule():
    assert render_markdown(" ---") == "<p> ---</p>"


def test_rule_after_a_list_closes_the_list():
    assert render_markdown("- a\n---") == "<ul>\n<li>a</li>\n</ul>\n<hr>"


# --- Nested lists and continuation lines --------------------------------------


def test_indented_item_nests_inside_the_item_above():
    assert render_markdown("- a\n  - b\n- d") == ("<ul>\n<li>a\n<ul>\n<li>b</li>\n</ul>\n</li>\n<li>d</li>\n</ul>")


def test_three_levels_of_nesting():
    md = "- a\n  - b\n    - c\n- d"
    assert render_markdown(md) == (
        "<ul>\n<li>a\n<ul>\n<li>b\n<ul>\n<li>c</li>\n</ul>\n</li>\n</ul>\n</li>\n<li>d</li>\n</ul>"
    )


def test_bullets_nested_inside_a_numbered_item():
    md = "1. a\n   - b\n   - c\n2. d"
    assert render_markdown(md) == ("<ol>\n<li>a\n<ul>\n<li>b</li>\n<li>c</li>\n</ul>\n</li>\n<li>d</li>\n</ol>")


def test_numbers_nested_inside_a_bullet_item_keep_their_start():
    md = "- a\n  2. b\n  3. c\n- d"
    assert render_markdown(md) == (
        '<ul>\n<li>a\n<ol start="2">\n<li>b</li>\n<li>c</li>\n</ol>\n</li>\n<li>d</li>\n</ul>'
    )


def test_return_from_two_levels_deep_to_the_top_level():
    md = "- a\n  - b\n    - c\n- d\n- e"
    assert render_markdown(md) == (
        "<ul>\n<li>a\n<ul>\n<li>b\n<ul>\n<li>c</li>\n</ul>\n</li>\n</ul>\n</li>\n<li>d</li>\n<li>e</li>\n</ul>"
    )


def test_return_to_a_middle_level_continues_that_list():
    md = "- a\n  - b\n    - c\n  - d"
    assert render_markdown(md) == (
        "<ul>\n<li>a\n<ul>\n<li>b\n<ul>\n<li>c</li>\n</ul>\n</li>\n<li>d</li>\n</ul>\n</li>\n</ul>"
    )


def test_item_indented_less_than_the_first_level_belongs_to_the_first_level():
    md = "   - a\n     - b\n - c"
    assert render_markdown(md) == ("<ul>\n<li>a\n<ul>\n<li>b</li>\n</ul>\n</li>\n<li>c</li>\n</ul>")


def test_switching_kind_at_a_nested_level_opens_the_other_kind_there():
    md = "- a\n  - b\n  1. c\n- d"
    assert render_markdown(md) == (
        "<ul>\n<li>a\n<ul>\n<li>b</li>\n</ul>\n<ol>\n<li>c</li>\n</ol>\n</li>\n<li>d</li>\n</ul>"
    )


def test_switching_kind_at_the_top_level_still_closes_the_list():
    assert render_markdown("- a\n1. b") == "<ul>\n<li>a</li>\n</ul>\n<ol>\n<li>b</li>\n</ol>"


def test_wrapped_line_under_a_numbered_item_continues_that_item():
    assert render_markdown("1. one\n   wrapped\n2. two") == "<ol>\n<li>one\nwrapped</li>\n<li>two</li>\n</ol>"


def test_several_continuation_lines_join_the_item():
    assert render_markdown("- a\n  b\n  c") == "<ul>\n<li>a\nb\nc</li>\n</ul>"


def test_continuation_line_under_a_nested_item_attaches_to_the_nested_item():
    md = "- a\n  - b\n    more b\n- c"
    assert render_markdown(md) == ("<ul>\n<li>a\n<ul>\n<li>b\nmore b</li>\n</ul>\n</li>\n<li>c</li>\n</ul>")


def test_continuation_line_text_gets_inline_rendering():
    assert render_markdown("- a\n  with **bold**") == "<ul>\n<li>a\nwith <strong>bold</strong></li>\n</ul>"


def test_line_indented_by_one_space_after_an_item_starts_a_paragraph():
    assert render_markdown("- a\n b") == "<ul>\n<li>a</li>\n</ul>\n<p> b</p>"


def test_unindented_line_after_an_item_starts_a_paragraph():
    assert render_markdown("- a\nb") == "<ul>\n<li>a</li>\n</ul>\n<p>b</p>"


def test_blank_line_ends_a_nested_list():
    md = "- a\n  - b\n\n  c"
    assert render_markdown(md) == "<ul>\n<li>a\n<ul>\n<li>b</li>\n</ul>\n</li>\n</ul>\n<p>  c</p>"


def test_tab_indented_lines_keep_their_old_rendering():
    assert render_markdown("- a\n\tb") == "<ul>\n<li>a</li>\n</ul>\n<p>\tb</p>"
    assert render_markdown("\t- a") == "<p>\t- a</p>"


def test_indented_fence_heading_table_and_trailing_comment_keep_their_old_rendering():
    assert render_markdown("- a\n  ## h") == "<ul>\n<li>a</li>\n</ul>\n<p>  ## h</p>"
    assert render_markdown("- a\n  | a | b |\n  |---|---|") == (
        "<ul>\n<li>a</li>\n</ul>\n<p>  | a | b |\n  |---|---|</p>"
    )
    assert render_markdown("- a\n  text <!-- src: a.py -->") == (
        "<ul>\n<li>a</li>\n</ul>\n<p>  text</p>\n<!-- src: a.py -->"
    )
    assert render_markdown("- a\n  ```\n  x\n  ```") == (
        "<ul>\n<li>a</li>\n</ul>\n<p>  <code></code><code>\n  x\n  </code><code></code></p>"
    )


def test_markup_in_a_nested_item_is_escaped():
    md = '- a\n  - <script>alert(1)</script> "q"'
    assert render_markdown(md) == (
        '<ul>\n<li>a\n<ul>\n<li>&lt;script&gt;alert(1)&lt;/script&gt; "q"</li>\n</ul>\n</li>\n</ul>'
    )


def test_markup_in_a_continuation_line_is_escaped():
    md = '- a\n  <script>alert(1)</script> "q"'
    assert render_markdown(md) == '<ul>\n<li>a\n&lt;script&gt;alert(1)&lt;/script&gt; "q"</li>\n</ul>'


# --- Table cells --------------------------------------------------------------


def test_pipe_inside_a_code_span_does_not_split_the_cell():
    md = "| a | b |\n|---|---|\n| `x: int | None` | y |"
    expected = (
        "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td><code>x: int | None</code></td><td>y</td></tr>\n</table>"
    )
    assert render_markdown(md) == expected


def test_escaped_pipe_is_a_literal_pipe_in_the_cell():
    md = "| a | b |\n|---|---|\n| x \\| y | z |"
    expected = "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td>x | y</td><td>z</td></tr>\n</table>"
    assert render_markdown(md) == expected


def test_code_span_pipe_and_escaped_pipe_in_one_row():
    md = "| a | b |\n|---|---|\n| `a | b` | x \\| y |"
    expected = "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td><code>a | b</code></td><td>x | y</td></tr>\n</table>"
    assert render_markdown(md) == expected


def test_escaped_pipe_inside_a_code_span_is_left_as_written():
    md = "| a |\n|---|\n| `a \\| b` |"
    expected = "<table>\n<tr><th>a</th></tr>\n<tr><td><code>a \\| b</code></td></tr>\n</table>"
    assert render_markdown(md) == expected


def test_header_with_code_spans_and_separator_count_the_same_cells():
    md = "| `a` | `b | c` |\n|---|---|\n| 1 | 2 |"
    expected = (
        "<table>\n<tr><th><code>a</code></th><th><code>b | c</code></th></tr>\n<tr><td>1</td><td>2</td></tr>\n</table>"
    )
    assert render_markdown(md) == expected


def test_row_with_more_cells_than_the_header_renders_as_before():
    md = "| a | b |\n|---|---|\n| 1 | 2 | 3 |"
    expected = "<table>\n<tr><th>a</th><th>b</th></tr>\n<tr><td>1</td><td>2</td><td>3</td></tr>\n</table>"
    assert render_markdown(md) == expected


def test_markup_in_a_cell_with_an_escaped_pipe_is_escaped():
    md = '| a |\n|---|\n| <script>x</script> \\| "q" |'
    expected = '<table>\n<tr><th>a</th></tr>\n<tr><td>&lt;script&gt;x&lt;/script&gt; | "q"</td></tr>\n</table>'
    assert render_markdown(md) == expected


# --- Emphasis inside blocks ---------------------------------------------------


def test_glob_patterns_in_a_paragraph_stay_literal():
    assert render_markdown("Matches *.py and *.ts files.") == "<p>Matches *.py and *.ts files.</p>"
    assert render_markdown("src/**/*.ts and lib/**/*.js") == "<p>src/**/*.ts and lib/**/*.js</p>"


def test_bold_phrase_wrapped_across_paragraph_lines_renders_bold():
    assert render_markdown("a **bold\nphrase** b") == "<p>a <strong>bold\nphrase</strong> b</p>"


# --- Finding closed HTML comments -------------------------------------------

# The regexes the scanners replaced, kept here as the reference they must equal.
_REFERENCE_CLOSED_COMMENT = r"<!--(?!-?>)(?:(?!--!?>).)*-->"
_REFERENCE_CLOSED_COMMENT_RE = re.compile(_REFERENCE_CLOSED_COMMENT, re.DOTALL)
_REFERENCE_TRAILING_COMMENT_RE = re.compile(r"^(?P<text>.*\S)\s*(?P<comment>" + _REFERENCE_CLOSED_COMMENT + r")\s*$")

_COMMENT_PIECES = ["<!--", "-->", "--!>", "<!-->", "<!--->", "-", ">", "!", " ", "a", "\n", "src:"]


def _generated_comment_strings() -> list[str]:
    rng = random.Random(0)
    return ["".join(rng.choice(_COMMENT_PIECES) for _ in range(rng.randint(1, 12))) for _ in range(5000)]


def test_closed_comment_scanner_finds_exactly_the_comments_the_reference_pattern_finds():
    for text in _generated_comment_strings():
        expected = [match.span() for match in _REFERENCE_CLOSED_COMMENT_RE.finditer(text)]
        assert closed_comment_spans(text) == expected, repr(text)


def test_trailing_comment_split_equals_the_reference_pattern_on_single_lines():
    lines = [text for text in _generated_comment_strings() if "\n" not in text]
    assert len(lines) > 1000
    for line in lines:
        match = _REFERENCE_TRAILING_COMMENT_RE.match(line)
        expected = None if match is None else (match.group("text"), match.group("comment"))
        assert split_trailing_comment(line) == expected, repr(line)


def test_many_comment_openers_with_no_closer_render_in_linear_time():
    start = time.perf_counter()
    render_markdown("<!-- " * 400_000)
    assert time.perf_counter() - start < 2


def test_many_comment_openers_after_text_with_no_closer_render_in_linear_time():
    start = time.perf_counter()
    render_markdown("text <!-- " * 200_000)
    assert time.perf_counter() - start < 2


def test_opener_overlapping_a_bang_terminator_can_still_be_closed_later():
    # "--!>" ends the first comment, but the "<!--" that ends right inside it
    # starts its content after it, so a browser closes that one at "-->".
    assert closed_comment_spans("<!-- a<!---!> b -->") == [(6, 19)]
    assert closed_comment_spans("<!-- a<!--!> b -->") == [(6, 18)]
