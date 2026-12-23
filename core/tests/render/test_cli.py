"""Tests for the ``render_html.py`` CLI entrypoint (Task 31).

Invoked as a real subprocess, never by importing internals -- matching the
convention ``core/tests/scan/test_cli.py`` established for
``build_repo_map.py`` (Milestone 5): this is the actual entry point users
will invoke, so these tests exercise exactly that surface (argv parsing,
exit codes, and the written file's content), not the Python API
(``assemble_html`` et al.) already covered by ``test_nav.py``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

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


# --- A guide holding a recognizable credential is refused ----------------
#
# Sample credentials are joined from pieces so that secret scanners watching
# this repository do not report the tests themselves.

_SAMPLE_CREDENTIALS = {
    "aws_access_key": "AKIA" + "ABCDEFGH23456789",
    "github_pat": "ghp" + "_" + "a1B2" * 9,
    "slack_token": "xoxb" + "-" + "123456789012-abcdefghijkl",
    "jwt": "eyJ" + "hbGciOiJ9" + "." + "eyJ" + "zdWIiOiJ9" + "." + "c2lnbmF0dXJl",
    "private_key": "-----BEGIN " + "PRIVATE KEY-----\nc2FtcGxl\n-----END " + "PRIVATE KEY-----",
}


@pytest.mark.parametrize("type_name", sorted(_SAMPLE_CREDENTIALS))
def test_guide_with_a_credential_is_refused_without_repeating_it(tmp_path, type_name):
    credential = _SAMPLE_CREDENTIALS[type_name]
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(f"# Title\n\nText.\n\n{credential}\n", encoding="utf-8")
    guide_html = tmp_path / "guide.html"

    result = _run_cli([str(guide_md), "--out", str(guide_html)])

    assert result.returncode == 1
    assert not guide_html.exists()
    assert f"line 5: {type_name}" in result.stderr
    for part in credential.splitlines():
        assert part not in result.stdout + result.stderr


def test_credential_inside_an_html_comment_is_refused(tmp_path):
    # Comments are invisible on the page but stay in guide.html's source.
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(f"# Title\n<!-- {_SAMPLE_CREDENTIALS['github_pat']} -->\n", encoding="utf-8")

    result = _run_cli([str(guide_md)])

    assert result.returncode == 1
    assert "line 2: github_pat" in result.stderr
    assert not (tmp_path / "guide.html").exists()


def test_credential_in_the_title_is_refused(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")
    credential = _SAMPLE_CREDENTIALS["aws_access_key"]

    result = _run_cli([str(guide_md), "--title", f"Guide {credential}"])

    assert result.returncode == 1
    assert "--title: aws_access_key" in result.stderr
    assert credential not in result.stderr
    assert not (tmp_path / "guide.html").exists()


def test_refused_guide_leaves_an_earlier_render_alone_and_says_so(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(f"{_SAMPLE_CREDENTIALS['jwt']}\n", encoding="utf-8")
    guide_html = tmp_path / "guide.html"
    guide_html.write_text("earlier render", encoding="utf-8")

    result = _run_cli([str(guide_md)])

    assert result.returncode == 1
    assert guide_html.read_text(encoding="utf-8") == "earlier render"
    assert "earlier render" in result.stderr


def test_guide_that_only_discusses_secrets_still_renders(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(
        "# Title\n\nThe API reads `API_SECRET` and `DB_PASSWORD` from `.env`.\n\n"
        "token: issued by the login endpoint and checked on every request\n\n"
        "Built from commit 550e8400e29b41d4a716446655440000deadbeef.\n\n"
        "The scan redacted 3 values (`aws_access_key`, `github_pat`), such as keys starting `AKIA`.\n",
        encoding="utf-8",
    )

    result = _run_cli([str(guide_md)])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert (tmp_path / "guide.html").exists()


# --- Output paths that cannot or must not be written ---------------------


def test_out_naming_an_existing_directory_exits_one_with_one_error_line(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    result = _run_cli([str(guide_md), "--out", str(out_dir)])

    assert result.returncode == 1
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1, f"stderr: {result.stderr}"
    assert lines[0].startswith("error:")
    assert "Traceback" not in result.stderr


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_an_output_directory_that_is_a_junction_below_the_current_directory_is_refused(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(work / "out"), str(target)], check=True, capture_output=True)
    guide_md = work / "guide.md"
    guide_md.write_text(_FIXTURE_MD, encoding="utf-8")

    result = _run_cli(["guide.md", "--out", str(Path("out") / "guide.html")], cwd=str(work))

    assert result.returncode == 1
    assert "is a link" in result.stderr
    assert "Traceback" not in result.stderr
    assert list(target.iterdir()) == []
