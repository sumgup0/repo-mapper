"""Render a Markdown guide into a self-contained ``guide.html``.

This is the entry point for Milestone 7's renderer: given a hand-written or
LLM-authored ``guide.md`` (Markdown with fenced ```mermaid blocks), produce
a single ``guide.html`` file with the project's dark-theme shell, rendered
Markdown content, a sticky nav built from its headings, and the pinned
Mermaid.js source inlined so the result never depends on a CDN at view
time. Runtime code stays stdlib-only per the project conventions; only
``sys.path`` needs adjusting so ``repomapper`` (living under ``core/``, a
sibling of this ``scripts/`` directory) is importable when this file is
run directly.

This renderer does not read ``repo-map.json`` -- it is a pure
``guide.md -> guide.html`` converter. The LLM-driven phases that read
``repo-map.json`` and write ``guide.md`` are separate, later work.

It refuses to render a guide that holds a credential in one of the formats the
scanner recognizes, because ``guide.html`` is the file people share. It knows
only those formats: a guide that renders is not proven free of secrets.

Usage::

    python core/scripts/render_html.py <guide.md> [--out PATH] [--title TITLE]

See ``python core/scripts/render_html.py --help`` for the full flag
reference.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# ``repomapper`` lives under ``core/repomapper``; this script lives under
# ``core/scripts``. Insert core/ (this file's parent's parent) at the front
# of sys.path so `import repomapper` resolves the same way
# core/tests/conftest.py already makes it resolve for the test suite,
# without requiring repomapper to be pip-installed. Matches
# build_repo_map.py's setup exactly.
_CORE_DIR = Path(__file__).resolve().parent.parent
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

from repomapper.artifacts import ArtifactError, refuse_link, write_text_artifact  # noqa: E402
from repomapper.render.nav import assemble_html  # noqa: E402  (see sys.path setup above)
from repomapper.scan.secrets import find_secrets  # noqa: E402

DEFAULT_TITLE = "Repository Guide"

_SHELL_PATH = _CORE_DIR / "assets" / "shell.html"
_MERMAID_JS_PATH = _CORE_DIR / "assets" / "mermaid.min.js"
_NOTICES_PATH = _CORE_DIR / "assets" / "THIRD_PARTY_NOTICES.txt"

_EPILOG = """\
examples:
  # Render a guide with the default title, writing guide.html next to it.
  python core/scripts/render_html.py path/to/guide.md

  # Render with an explicit title and output path.
  python core/scripts/render_html.py path/to/guide.md \\
      --out /tmp/guide.html --title "My Project Guide"
"""


def _default_out_path(guide_md_path: Path) -> Path:
    """Default ``--out``: ``guide.html`` next to the input file.

    From the path as given, not ``resolve()``: a link must not move the output.
    """
    return Path(os.path.abspath(guide_md_path)).parent / "guide.html"


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render_html.py",
        description=(
            "Render a Markdown guide (with fenced ```mermaid blocks) into a "
            "single self-contained guide.html file: dark-theme shell, "
            "rendered Markdown content, a heading-derived sticky nav, and "
            "the pinned Mermaid.js source inlined so the result never "
            "depends on a CDN. Refuses, with exit code 1, a guide that holds a "
            "credential in a recognized format."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "guide_md_path",
        type=Path,
        help="Path to the input guide.md file.",
    )
    parser.add_argument(
        "--out",
        default=None,
        type=Path,
        help="Output path for guide.html. Default: guide.html next to guide_md_path.",
    )
    parser.add_argument(
        "--title",
        default=DEFAULT_TITLE,
        help=f'Page title, used in <title> and the top <h1>. Default: "{DEFAULT_TITLE}".',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_argument_parser()
    args = parser.parse_args(argv)

    guide_md_path: Path = args.guide_md_path
    out_path = args.out if args.out is not None else _default_out_path(guide_md_path)

    try:
        guide_source = refuse_link(guide_md_path)
    except ArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # "utf-8-sig" strips a leading BOM if present and behaves exactly like
    # "utf-8" otherwise. Without it, a BOM lands at the start of the first
    # line and defeats every line-anchored block rule: a BOM'd "# Title"
    # rendered as a literal paragraph instead of an <h1>, and dropped out of
    # the heading-derived nav entirely. UnicodeDecodeError is caught
    # alongside OSError so a non-UTF-8 input is a reported usage error
    # rather than a traceback.
    try:
        md = guide_source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: could not read {guide_md_path} ({exc}).", file=sys.stderr)
        return 1

    # Report where each credential is and its type, never the credential itself.
    findings = [f"line {line}: {type_name}" for line, type_name in find_secrets(md)]
    findings += [f"--title: {type_name}" for _, type_name in find_secrets(args.title)]
    if findings:
        print(f"error: {guide_md_path} was not rendered because it holds credentials:", file=sys.stderr)
        for finding in findings:
            print(f"  - {finding}", file=sys.stderr)
        print("Remove each one, or name the setting that holds it, then render again.", file=sys.stderr)
        if out_path.exists():
            print(f"{out_path} is from an earlier render and was not changed; check it too.", file=sys.stderr)
        return 1

    try:
        shell = _SHELL_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: could not read shell template {_SHELL_PATH} ({exc}).", file=sys.stderr)
        return 1

    try:
        mermaid_js = _MERMAID_JS_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: could not read vendored mermaid.js {_MERMAID_JS_PATH} ({exc}).", file=sys.stderr)
        return 1

    try:
        notices = _NOTICES_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: could not read third-party notices {_NOTICES_PATH} ({exc}).", file=sys.stderr)
        return 1

    html = assemble_html(md, args.title, shell, mermaid_js, notices)

    try:
        write_text_artifact(out_path, html)
    except ArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
