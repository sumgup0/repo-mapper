"""A guide must not be able to run code in the browser that opens it.

Guide text can be copied from the repository being mapped, which is not
trusted, and ``guide.html`` is a file people share. These tests cover each way
author text reaches the page. They compare strings rather than parse the HTML,
because ``html.parser`` disagrees with browsers about where a comment ends on
some of the Python versions this project supports.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from repomapper.render.blocks import render_markdown
from repomapper.render.markdown import render_inline
from repomapper.render.nav import assemble_html

_SHELL = Path(__file__).resolve().parents[2] / "assets" / "shell.html"
_IMG = "<img src=x onerror=document.body.dataset.ran=1>"


# --- Mermaid fences ---------------------------------------------------------


def test_markup_in_a_mermaid_label_is_escaped():
    result = render_markdown(f'```mermaid\nflowchart LR\n  A["x"] --> B["{_IMG}"]\n```')
    assert "<img" not in result
    assert "&lt;img src=x onerror=document.body.dataset.ran=1&gt;" in result


def test_mermaid_fence_cannot_close_its_own_element():
    result = render_markdown("```mermaid\n</pre><script>alert(1)</script>\n```")
    assert result.count("</pre>") == 1
    assert "<script" not in result


def test_entity_written_in_a_mermaid_fence_is_escaped_once_so_mermaid_reads_it_back_unchanged():
    # Mermaid decodes the element's source exactly once.
    result = render_markdown('```mermaid\nflowchart LR\n  A["a &lt; b"]\n```')
    assert "a &amp;lt; b" in result


def test_shell_starts_mermaid_in_strict_mode():
    shell = _SHELL.read_text(encoding="utf-8")
    assert 'securityLevel:"strict"' in shell
    assert shell.count("securityLevel") == 1


def test_shell_forbids_loading_anything_from_another_server():
    # A diagram label can hold an <img>, and a diagram's own CSS can hold a
    # url(). Loading either would tell that server the guide was opened. The
    # policy only covers what follows it, so it has to come first.
    shell = _SHELL.read_text(encoding="utf-8")
    policy = (
        '<meta http-equiv="Content-Security-Policy" content="'
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'\"/>"
    )
    assert shell.count(policy) == 1
    assert shell.index(policy) < min(shell.index("<style"), shell.index("<script"), shell.index("{{"))


# --- HTML comments ----------------------------------------------------------


@pytest.mark.parametrize(
    "md",
    [
        f"<!-- src: a.py --> {_IMG}",
        f"<!-- src: a.py -->{_IMG}<!-- src: b.py -->",
        f"<!-- src: a.py --> text\n{_IMG}\n<!-- src: b.py -->",
        # Browsers end a comment in these places too, not only at "-->".
        f"<!-->{_IMG} -->",
        f"<!--->{_IMG} -->",
        f"<!-- a --!>{_IMG} -->",
        f"<!--\na --!>\n{_IMG}\n-->",
        f"Text. <!-->{_IMG} -->",
        f"Text. <!--->{_IMG} -->",
        f"Text. <!-- a --!>{_IMG} -->",
    ],
)
def test_markup_outside_what_a_browser_treats_as_the_comment_is_escaped(md):
    result = render_markdown(md)
    assert "<img" not in result
    assert "&lt;img" in result


def test_comment_that_never_closes_is_escaped_so_it_cannot_swallow_the_page():
    result = render_markdown("<!-- src: a.py\n\nText.")
    assert "<!--" not in result
    assert "&lt;!-- src: a.py" in result


def test_text_after_a_leading_comment_keeps_the_comment_intact():
    assert render_markdown("<!-- src: a.py --> Text.") == "<!-- src: a.py -->\n<p>Text.</p>"


def test_two_comments_on_one_line_both_survive():
    result = render_markdown("<!-- src: a.py --> <!-- why: b.md -->")
    assert result == "<!-- src: a.py -->\n<!-- why: b.md -->"


# --- Links ------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert%281%29",
        "JaVaScRiPt:alert%281%29",
        " javascript:alert%281%29",
        "java\tscript:alert%281%29",
        "java\nscript:alert%281%29",
        "\x01javascript:alert%281%29",
        "vbscript:x",
        "data:text/html,x",
    ],
)
def test_link_with_a_scheme_outside_the_allowed_ones_is_left_as_text(url):
    result = render_inline(f"[x]({url})")
    assert "<a" not in result
    assert "[x](" in result


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com/a",
        "HTTP://x.com",
        "mailto:a@example.com",
        "#overview",
        "docs/a.md",
        "src/a.py:12",
        "?q=a:b",
        "",
    ],
)
def test_ordinary_link_targets_still_make_links(url):
    assert render_inline(f"[x]({url})") == f'<a href="{url}">x</a>'


_OTHER_HOST_TARGETS = ["//host/share/x", "\\\\host\\share\\x", "/\\host/x", "\\/host/x"]


@pytest.mark.parametrize(
    "url",
    [
        *_OTHER_HOST_TARGETS,
        *(prefix + target for prefix in (" ", "\t", "\n") for target in _OTHER_HOST_TARGETS),
        *(target[0] + "\t" + target[1:] for target in _OTHER_HOST_TARGETS),
    ],
)
def test_link_target_naming_another_host_without_a_scheme_is_left_as_text(url):
    # A guide is opened from disk, so "//host/x" resolves against file: and one
    # click would make a Windows reader's machine connect to that host.
    result = render_inline(f"[x]({url})")
    assert "href" not in result
    assert "[x](" in result


@pytest.mark.parametrize(
    "url",
    ["/docs/a.md", "docs/a.md", "./a.md", "../a.md", "#section", "?q=1", "https://example.com/a"],
)
def test_relative_and_single_slash_link_targets_still_make_links(url):
    assert render_inline(f"[x]({url})") == f'<a href="{url}">x</a>'


def test_quote_in_a_link_url_cannot_end_the_attribute():
    result = render_inline('[x](a" autofocus onfocus="alert`1`)')
    assert result.count('"') == 2


def test_quote_in_a_code_span_inside_a_link_url_cannot_end_the_attribute():
    result = render_inline('[x](a`" autofocus onfocus=alert;"`)')
    assert result == '<a href="a`&quot; autofocus onfocus=alert;&quot;`">x</a>'


# --- Filling the shell ------------------------------------------------------


def test_title_is_escaped():
    result = assemble_html("Text.", f"</title>{_IMG} & more", "<title>{{TITLE}}</title>", "")
    assert result == "<title>&lt;/title&gt;&lt;img src=x onerror=document.body.dataset.ran=1&gt; &amp; more</title>"


def test_placeholder_written_in_a_guide_is_not_filled_in():
    # Filled in, the page body (whose text keeps its quotes) would land inside
    # the nav link's href and could end that attribute.
    md = '" autofocus onfocus="alert(1)\n\n## [x](https://x.com/{{CONTENT}})'
    result = assemble_html(md, "{{NAV}}", "{{TITLE}}|{{NAV}}|{{CONTENT}}|{{MERMAID_JS}}", "JS")
    title, nav, content, js = result.split("|")
    assert title == "{{NAV}}"
    assert "onfocus" not in nav
    assert 'href="https://x.com/{{CONTENT}}"' in nav
    assert content.count("onfocus") == 1
    assert js == "JS"
