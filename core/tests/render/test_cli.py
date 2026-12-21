"""Tests for the ``render_html.py`` CLI entrypoint (Task 31).

Invoked as a real subprocess, never by importing internals -- matching the
convention ``core/tests/scan/test_cli.py`` established for
``build_repo_map.py`` (Milestone 5): this is the actual entry point users
will invoke, so these tests exercise exactly that surface (argv parsing,
exit codes, and the written file's content), not the Python API
(``assemble_html`` et al.) already covered by ``test_nav.py``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "render_html.py"
_ASSETS = Path(__file__).resolve().parents[2] / "assets"

_FIXTURE_MD = """\
# Test Guide

## Overview

A paragraph with a [link](https://example.com) and `inline code`.

## Diagram

<!-- src: a.py -->

```mermaid
flowchart TD
  A --> B
```
"""


def _run_cli(args, cwd=None, timeout=30):
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        timeout=timeout,
    )


def test_help_exits_zero_and_shows_usage():
    result = _run_cli(["--help"])
    assert result.returncode == 0
    assert "usage" in result.stdout.lower()


def test_renders_fixture_guide_to_self_contained_html(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html), "--title", "Test Guide"])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert guide_html.exists()

    raw = guide_html.read_bytes()
    # Valid UTF-8.
    text = raw.decode("utf-8")

    # Title landed in <title>.
    assert "<title>Test Guide</title>" in text

    # The vendored mermaid.js is inlined verbatim -- look for content
    # specific to the pinned version and the init call, not a CDN URL.
    assert "mermaid.initialize(" in text
    assert len(text) > 3_000_000, "expected the ~3.5MB vendored mermaid.js to be inlined"

    # Zero external script references -- self-contained document.
    import re

    script_srcs = re.findall(r'<script[^>]*\bsrc="([^"]*)"', text)
    assert not any(src.startswith("http") for src in script_srcs)

    # Nav entries match the fixture's h2 headings.
    assert '<a class="nav-h2" href="#overview">Overview</a>' in text
    assert '<a class="nav-h2" href="#diagram">Diagram</a>' in text
    assert '<h2 id="overview">Overview</h2>' in text
    assert '<h2 id="diagram">Diagram</h2>' in text


def test_html_comment_and_mermaid_survive_in_rendered_output(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    text = guide_html.read_text(encoding="utf-8")
    assert "<!-- src: a.py -->" in text
    assert "flowchart TD" in text
    assert "&lt;" not in text.split('<pre class="mermaid">')[1].split("</pre>")[0]


def test_output_is_utf8_with_unix_newlines(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    raw = guide_html.read_bytes()
    assert b"\r\n" not in raw
    raw.decode("utf-8")


def test_default_title_when_not_specified(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("# Just a heading\n", encoding="utf-8")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    text = guide_html.read_text(encoding="utf-8")
    assert "<title>Repository Guide</title>" in text


def test_default_out_path_is_sibling_guide_html(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")

    result = _run_cli([str(guide_md)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    default_out = tmp_path / "guide.html"
    assert default_out.exists()


def test_missing_input_file_gives_actionable_error(tmp_path):
    missing_md = tmp_path / "does_not_exist.md"
    result = _run_cli([str(missing_md)])

    assert result.returncode != 0
    assert "Traceback (most recent call last)" not in result.stderr


def test_bom_prefixed_guide_still_renders_its_first_heading(tmp_path):
    # A UTF-8 BOM ahead of "# Title" made the line unrecognizable to the
    # heading rule: it rendered as a literal paragraph containing the
    # BOM followed by "# Title", and dropped out of the nav entirely.
    # Editors on Windows write BOMs routinely.
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("# Title\n\n## Overview\n\nText.\n", encoding="utf-8-sig")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    text = guide_html.read_text(encoding="utf-8")
    assert '<h1 id="title">Title</h1>' in text
    assert "\ufeff" not in text


def test_non_utf8_input_gives_concise_error_not_traceback(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_bytes(b"# Title \xff\xfe not utf-8\n")

    result = _run_cli([str(guide_md)])

    assert result.returncode == 1
    assert "Traceback (most recent call last)" not in result.stderr
    assert "could not read" in result.stderr


def test_guide_carries_the_licenses_of_the_code_it_embeds(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    text = guide_html.read_text(encoding="utf-8")
    notices = (_ASSETS / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    assert text.count(notices) == 1
    assert "{{THIRD_PARTY_NOTICES}}" not in text


def test_notices_cover_the_vendored_mermaid_version():
    notices = (_ASSETS / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    version = (_ASSETS / "MERMAID_VERSION").read_text(encoding="utf-8").strip()
    assert f"\nmermaid {version}\n" in notices
    assert "Knut Sveidqvist" in notices


def test_notices_cannot_end_the_script_element_that_holds_them():
    notices = (_ASSETS / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8").lower()
    assert "</script" not in notices
    assert "<!--" not in notices
