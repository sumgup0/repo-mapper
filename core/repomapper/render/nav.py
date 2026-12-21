"""Sticky-nav builder and final HTML assembly (Task 30).

Two entry points:

* ``build_nav(md)`` scans ``md`` for ``##``/``###`` ATX headings (h1 is the
  page title, not nav-worthy; h4 is too granular for a sticky nav -- see
  ``repomapper.render.blocks`` for the full heading-level story) and
  returns an HTML string of level-classed
  ``<a class="nav-h2|nav-h3" href="#slug">Heading text</a>`` entries in
  document order. The classes drive the shell's two-tier nav hierarchy:
  h2-derived entries render as section headers, h3-derived entries indent
  beneath them (see the nav rules in ``core/assets/shell.html``).
* ``assemble_html(md, title, shell, mermaid_js, notices)`` renders ``md`` to HTML
  body content, builds its nav, and fills a shell template's five
  placeholders (``{{TITLE}}``, ``{{NAV}}``, ``{{CONTENT}}``,
  ``{{MERMAID_JS}}``, ``{{THIRD_PARTY_NOTICES}}``) to produce the final, self-contained guide.html
  string.

The one property that must hold across this module and
``repomapper.render.blocks`` is that a nav entry's ``href="#slug"`` and the
corresponding rendered heading's ``id="slug"`` are always the same string.
Both call ``repomapper.render.markdown.slugify`` on the (plain, pre-render)
heading text, so there is exactly one place the slugging scheme is defined
-- see that module's docstring for the full rationale.
"""

from __future__ import annotations

import re

from repomapper.render.blocks import render_markdown
from repomapper.render.markdown import render_inline, slugify

# Matches only h2/h3 (## or ###, not # or ####) -- deliberately narrower
# than blocks.py's _ATX_HEADING_RE, which accepts h1 through h4.
_NAV_HEADING_RE = re.compile(r"^(##|###)\s+(.*)$", re.MULTILINE)


def build_nav(md: str) -> str:
    """Return an HTML string of nav ``<a>`` entries for ``md``'s h2/h3 headings.

    Entries appear in the same order as their headings appear in ``md``.
    Returns ``""`` (not an error) when ``md`` has no h2/h3 headings at all.
    Heading text is rendered via ``render_inline`` (so e.g. a `` `code` ``
    span in a heading still renders as ``<code>`` inside the nav link, just
    as it does in the heading itself), while the slug used for the anchor
    is computed from the raw heading text via ``slugify`` -- matching
    exactly how ``render_markdown`` computes the corresponding heading's
    ``id``.
    """
    entries: list[str] = []
    for match in _NAV_HEADING_RE.finditer(md):
        heading_text = match.group(2)
        slug = slugify(heading_text)
        level_class = "nav-h2" if match.group(1) == "##" else "nav-h3"
        entries.append(f'<a class="{level_class}" href="#{slug}">{render_inline(heading_text)}</a>')
    return "\n".join(entries)


def assemble_html(md: str, title: str, shell: str, mermaid_js: str, notices: str = "") -> str:
    """Render ``md`` and fill ``shell``'s placeholders to produce final HTML.

    ``shell`` must contain the placeholders ``{{TITLE}}``, ``{{NAV}}``,
    ``{{CONTENT}}``, ``{{MERMAID_JS}}`` and ``{{THIRD_PARTY_NOTICES}}`` (see ``core/assets/shell.html``).
    ``mermaid_js`` is substituted as the literal, complete vendored
    mermaid.js source -- inlined directly into the shell's ``<script>`` tag,
    never referenced by a ``src="..."`` URL -- which is what makes the
    resulting document self-contained (no network dependency to render
    diagrams). ``notices`` holds the licenses of that source, which have to
    travel with every copy of it. ``title`` is inserted verbatim into both the shell's
    ``<title>`` and its ``<h1>`` slot; callers are responsible for passing
    already-safe plain text (this project's CLI always does).

    Substitution order does not matter here since none of ``content``,
    ``nav``, ``mermaid_js`` or ``notices`` can themselves contain a literal
    ``{{...}}`` placeholder token that would be mistaken for one of the
    shell's own markers -- rendered Markdown output never emits that
    syntax, and the vendored JS predates and is unrelated to it.
    """
    content = render_markdown(md)
    nav = build_nav(md)

    result = shell
    result = result.replace("{{TITLE}}", title)
    result = result.replace("{{NAV}}", nav)
    result = result.replace("{{CONTENT}}", content)
    result = result.replace("{{THIRD_PARTY_NOTICES}}", notices)
    result = result.replace("{{MERMAID_JS}}", mermaid_js)
    return result
