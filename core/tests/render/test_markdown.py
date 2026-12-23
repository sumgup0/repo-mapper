"""Tests for ``repomapper.render.markdown.render_inline`` (Task 28).

Covers the inline-span subset this renderer supports: code spans, bold,
italic, links, and HTML-escaping of everything else. Precedence between
these (code spans processed first and protected from further substitution)
is exercised directly by ``test_bold_around_code_span`` and
``test_no_escape_inside_code``, since ordering bugs are the classic failure
mode for hand-rolled inline markdown.
"""

from __future__ import annotations

from repomapper.render.markdown import render_inline


def test_code_span():
    assert render_inline("use `foo()` here") == "use <code>foo()</code> here"


def test_bold():
    assert render_inline("**bold**") == "<strong>bold</strong>"


def test_italic():
    assert render_inline("*italic*") == "<em>italic</em>"


def test_link():
    assert render_inline("[text](https://x.com)") == '<a href="https://x.com">text</a>'


def test_html_escape_outside_code():
    assert render_inline("a < b & c > d") == "a &lt; b &amp; c &gt; d"


def test_no_escape_inside_code():
    # Content inside a code span is still HTML-escaped (so `<script>` in a
    # code span can't inject markup), but the backticks themselves are not
    # re-processed as further markdown syntax.
    assert render_inline("`a < b`") == "<code>a &lt; b</code>"


def test_bold_around_code_span():
    # Bold spanning text that itself contains a code span must not have its
    # `**` delimiters broken by the code-span substitution running after
    # bold, nor should the code span's escaped `<`/`>` be mistaken for a new
    # inline construct.
    assert render_inline("**bold with `code`**") == "<strong>bold with <code>code</code></strong>"


def test_multiple_code_spans_do_not_bleed_into_each_other():
    assert render_inline("`a` and `b`") == "<code>a</code> and <code>b</code>"


def test_bold_and_italic_together():
    assert render_inline("**bold** and *italic*") == "<strong>bold</strong> and <em>italic</em>"


def test_italic_does_not_consume_bold_delimiters():
    # A naive `*...*` regex applied before `**...**` would incorrectly match
    # the first `*` of `**bold**` as an italic delimiter. Bold must be
    # matched first so `**` is never split into two single `*`s.
    assert render_inline("**bold**") != "<em>*bold*</em>"


def test_link_text_is_not_reprocessed_as_bold():
    assert render_inline("[**bold link**](https://x.com)") == ('<a href="https://x.com"><strong>bold link</strong></a>')


def test_plain_text_unchanged():
    assert render_inline("just plain text") == "just plain text"


def test_ampersand_in_link_url_is_escaped():
    assert render_inline("[a](https://x.com?a=1&b=2)") == ('<a href="https://x.com?a=1&amp;b=2">a</a>')


def test_glob_with_single_stars_stays_literal():
    assert render_inline("Matches *.py and *.ts files.") == "Matches *.py and *.ts files."


def test_glob_with_double_stars_stays_literal():
    assert render_inline("src/**/*.ts and lib/**/*.js") == "src/**/*.ts and lib/**/*.js"


def test_bold_and_italic_at_word_edges_still_render():
    assert render_inline("(*note*)") == "(<em>note</em>)"
    assert render_inline("**bold**.") == "<strong>bold</strong>."
    assert render_inline("a **b** c") == "a <strong>b</strong> c"
    assert render_inline("[*a*, **b**; *c*: *d*!]") == "[<em>a</em>, <strong>b</strong>; <em>c</em>: <em>d</em>!]"
    assert render_inline("{*a*?}") == "{<em>a</em>?}"


def test_emphasis_inside_quotes_renders():
    assert render_inline('"*quoted*"') == '"<em>quoted</em>"'
    assert render_inline("'*quoted*'") == "'<em>quoted</em>'"
    assert render_inline('"**quoted**"') == '"<strong>quoted</strong>"'


def test_opening_marker_inside_a_word_stays_literal():
    assert render_inline("a*b*") == "a*b*"
    assert render_inline("a**b**") == "a**b**"


def test_closing_marker_inside_a_word_stays_literal():
    assert render_inline("*a*b") == "*a*b"
    assert render_inline("**a**b") == "**a**b"


def test_markers_that_do_not_hug_their_text_stay_literal():
    assert render_inline("a * b * c") == "a * b * c"
    assert render_inline("a ** b ** c") == "a ** b ** c"
    assert render_inline("** b **") == "** b **"
    assert render_inline("*a *") == "*a *"


def test_emphasis_may_span_one_line_break():
    assert render_inline("**bold\nphrase**") == "<strong>bold\nphrase</strong>"
    assert render_inline("*it\nalic*") == "<em>it\nalic</em>"


def test_emphasis_may_not_span_a_blank_line():
    assert render_inline("**bold\n\nphrase**") == "**bold\n\nphrase**"
    assert render_inline("*it\n  \nalic*") == "*it\n  \nalic*"


def test_markup_inside_emphasis_is_still_escaped():
    assert render_inline('**<script>"x"</script>**') == '<strong>&lt;script&gt;"x"&lt;/script&gt;</strong>'


def test_a_glob_before_real_emphasis_in_the_same_paragraph_does_not_open_an_italic():
    # The closing star pairs with the nearest opening one, so the stars of the
    # globs earlier in the sentence stay literal.
    html = render_inline("Matches *.py and *.ts files, **bold** and *this*.")

    assert html == "Matches *.py and *.ts files, <strong>bold</strong> and <em>this</em>."
