"""Sticky-nav builder and final HTML assembly (Task 30).

Two entry points:

* ``build_nav(md)`` takes the ``##``/``###`` headings of ``md`` (h1 is the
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
-- see that module's docstring for the full rationale. Both also take their
headings from ``repomapper.markdown_blocks.split_blocks``, so the nav never
links to a line the page does not draw as a heading.
"""

from __future__ import annotations

import html
import re

from repomapper.markdown_blocks import Heading, split_blocks
from repomapper.render.blocks import render_markdown
from repomapper.render.markdown import render_inline, slugify

_NAV_CLASS_BY_LEVEL = {2: "nav-h2", 3: "nav-h3"}

_PLACEHOLDER_RE = re.compile(r"\{\{(?:TITLE|NAV|CONTENT|THIRD_PARTY_NOTICES|MERMAID_JS)\}\}")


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
    for block in split_blocks(md):
        if isinstance(block, Heading) and block.level in _NAV_CLASS_BY_LEVEL:
            level_class = _NAV_CLASS_BY_LEVEL[block.level]
            entries.append(f'<a class="{level_class}" href="#{slugify(block.text)}">{render_inline(block.text)}</a>')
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
    travel with every copy of it. ``title`` is plain text; it is escaped here for
    the shell's ``<title>`` and ``<h1>`` slots.

    All placeholders are filled in one pass, so a value is never searched for
    placeholders itself. A guide can contain ``{{CONTENT}}`` as text; filling
    that in could put the page body inside a link's ``href``.
    """
    values = {
        "{{TITLE}}": html.escape(title),
        "{{NAV}}": build_nav(md),
        "{{CONTENT}}": render_markdown(md),
        "{{THIRD_PARTY_NOTICES}}": notices,
        "{{MERMAID_JS}}": mermaid_js,
    }
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group()], shell)
