"""Tests for ``repomapper.render.nav`` (Task 30): ``build_nav`` and
``assemble_html``.

``build_nav`` extracts a sticky-nav link list from ``##``/``###`` headings
in a Markdown document (h1 is the page title, not nav-worthy; h4 is too
granular for a sticky nav). Each heading's slug must match the ``id``
``render_markdown`` (Task 29) puts on the corresponding ``<h2>``/``<h3>``
element -- both call the same ``slugify`` helper, so this is tested
directly (``test_nav_hrefs_match_rendered_heading_ids``) rather than just
asserted.

``assemble_html`` fills a shell template's placeholders and is the final
guide.md -> guide.html entry point below the CLI (Task 31).
"""

from __future__ import annotations

from repomapper.render.blocks import render_markdown
from repomapper.render.markdown import slugify
from repomapper.render.nav import assemble_html, build_nav


def test_build_nav_includes_h2_and_h3():
    md = "## Section One\n### Subsection"
    nav = build_nav(md)
    assert '<a class="nav-h2" href="#section-one">Section One</a>' in nav
    assert '<a class="nav-h3" href="#subsection">Subsection</a>' in nav


def test_build_nav_skips_h1():
    md = "# Page Title\n## Real Section"
    nav = build_nav(md)
    assert "Page Title" not in nav
    assert '<a class="nav-h2" href="#real-section">Real Section</a>' in nav


def test_build_nav_skips_h4():
    md = "## Real Section\n#### Too Granular"
    nav = build_nav(md)
    assert '<a class="nav-h2" href="#real-section">Real Section</a>' in nav
    assert "Too Granular" not in nav


def test_build_nav_preserves_document_order():
    md = "## First\n## Second\n### Third"
    nav = build_nav(md)
    assert nav.index("First") < nav.index("Second") < nav.index("Third")


def test_build_nav_empty_for_no_headings():
    assert build_nav("Just a paragraph, no headings.") == ""


def test_nav_hrefs_match_rendered_heading_ids():
    md = "# Title\n\n## Alpha Beta\n\nSome text.\n\n### Gamma Delta\n\nMore text."
    nav = build_nav(md)
    rendered = render_markdown(md)

    for heading_text in ("Alpha Beta", "Gamma Delta"):
        slug = slugify(heading_text)
        assert f'href="#{slug}"' in nav
        assert f'id="{slug}"' in rendered


def test_assemble_html_fills_all_placeholders():
    shell = "<title>{{TITLE}}</title><nav>{{NAV}}</nav><main>{{CONTENT}}</main><script>{{MERMAID_JS}}</script>"
    md = "## Section\n\nHello."
    result = assemble_html(md, "My Guide", shell, "console.log('mermaid');")

    assert "<title>My Guide</title>" in result
    assert '<a class="nav-h2" href="#section">Section</a>' in result
    assert '<h2 id="section">Section</h2>' in result
    assert "<p>Hello.</p>" in result
    assert "console.log('mermaid');" in result
    assert "{{TITLE}}" not in result
    assert "{{NAV}}" not in result
    assert "{{CONTENT}}" not in result
    assert "{{MERMAID_JS}}" not in result


def test_assemble_html_is_self_contained_no_cdn_script_src():
    shell = '<html><script>{{MERMAID_JS}}</script><script src="{{SHOULD_NOT_EXIST}}"></script></html>'
    md = "# Title"
    mermaid_js = "var mermaid = {};"
    result = assemble_html(md, "Title", shell, mermaid_js)

    # The literal vendored JS source is embedded directly (not a CDN URL).
    assert mermaid_js in result
    # Self-containment check: no external http(s) script reference anywhere.
    assert "http://" not in _script_src_snippets(result)
    assert "https://" not in _script_src_snippets(result)


def _script_src_snippets(html: str) -> str:
    """Extract just the ``<script src=...>`` attribute values from ``html``.

    A narrow helper so the self-containment assertion in the test above
    checks specifically what the task brief calls out (script src
    attributes), not incidentally flagging an unrelated http(s) string
    that might legitimately appear elsewhere in rendered content (e.g. a
    link href in the guide body).
    """
    import re

    return " ".join(re.findall(r'<script[^>]*\bsrc="([^"]*)"', html))


def test_nav_links_only_to_headings_the_page_draws():
    # A "##" line inside a code fence or an HTML comment is not a heading, and a
    # bare "##" does not take the next line as its text. Each used to get a nav
    # entry whose anchor was nowhere in the page.
    import re

    md = (
        "# Title\n\n## Real\n\n"
        "```text\n## In a fence\n```\n\n"
        "<!--\n## In a comment\n-->\n\n"
        "##\nstray\n\n### Also real\n"
    )

    hrefs = re.findall(r'href="#([^"]*)"', build_nav(md))
    ids = re.findall(r'<h[1-4] id="([^"]*)"', render_markdown(md))

    assert hrefs == ["real", "also-real"]
    assert set(hrefs) <= set(ids)
