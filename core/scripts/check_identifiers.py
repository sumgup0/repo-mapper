"""Validate a guide.md's claims against a scanned repo-map.json (the oracle).

This is the entry point for Milestone 8's identifier oracle: given an
already-written ``guide.md`` (Markdown source, not rendered HTML -- see
``repomapper.oracle.identifiers``'s module docstring for why the source is
sufficient) and the ``repo-map.json`` the same repo was scanned into, check
every explicit citation (``<!-- src: ... -->`` / ``<!-- why: ... -->``) and
every file/symbol-shaped Mermaid diagram node against what the scanner
actually found. A reference that resolves against none of the scanned
file paths, the reconstructed Python dotted-module namespace, or the
coarse top-level module groupings is reported as a hard failure -- this is
the project's core anti-hallucination guard: a guide must never assert
repo structure the scan cannot back up.

Runtime code stays stdlib-only per the project conventions; only
``sys.path`` needs adjusting so ``repomapper`` (living under ``core/``, a
sibling of this ``scripts/`` directory) is importable when this file is run
directly.

Usage::

    python core/scripts/check_identifiers.py <guide.md> <repo-map.json> \\
        [--report PATH]

See ``python core/scripts/check_identifiers.py --help`` for the full flag
reference.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

# ``repomapper`` lives under ``core/repomapper``; this script lives under
# ``core/scripts``. Insert core/ (this file's parent's parent) at the front
# of sys.path so `import repomapper` resolves the same way
# core/tests/conftest.py already makes it resolve for the test suite,
# without requiring repomapper to be pip-installed. Matches
# build_repo_map.py's / render_html.py's setup exactly.
_CORE_DIR = Path(__file__).resolve().parent.parent
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

from repomapper.oracle.identifiers import Report, check  # noqa: E402  (see sys.path setup above)

_EPILOG = """\
examples:
  # Check a guide against its repo-map.json, writing a report next to the guide.
  python core/scripts/check_identifiers.py path/to/guide.md path/to/repo-map.json

  # Write the report to an explicit path.
  python core/scripts/check_identifiers.py path/to/guide.md path/to/repo-map.json \\
      --report /tmp/coverage-oracle.json
"""


def _default_report_path(guide_md_path: Path) -> Path:
    """Default ``--report``: ``coverage-oracle.json`` next to the input guide."""
    return guide_md_path.resolve().parent / "coverage-oracle.json"


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_identifiers.py",
        description=(
            "Validate a guide.md's citations and Mermaid diagram references "
            "against a scanned repo-map.json: the anti-hallucination oracle "
            "that catches a guide asserting fabricated files, modules, or "
            "dependency-graph symbols."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "guide_md_path",
        type=Path,
        help="Path to the guide.md file to check (Markdown source, not rendered HTML).",
    )
    parser.add_argument(
        "repo_map_json_path",
        type=Path,
        help="Path to the repo-map.json the same repository was scanned into.",
    )
    parser.add_argument(
        "--report",
        dest="report_path",
        default=None,
        type=Path,
        help=(
            "Output path for the JSON coverage report. Default: "
            "coverage-oracle.json next to guide_md_path."
        ),
    )
    return parser


def _report_to_dict(report: Report) -> dict:
    return {
        "hard_failures": report.hard_failures,
        "soft_flags": report.soft_flags,
        "ok": report.ok,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_argument_parser()
    args = parser.parse_args(argv)

    guide_md_path: Path = args.guide_md_path
    repo_map_json_path: Path = args.repo_map_json_path
    report_path = (
        args.report_path if args.report_path is not None else _default_report_path(guide_md_path)
    )

    try:
        md = guide_md_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: could not read {guide_md_path} ({exc}).", file=sys.stderr)
        return 1

    try:
        repo_map_text = repo_map_json_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: could not read {repo_map_json_path} ({exc}).", file=sys.stderr)
        return 1

    try:
        repo_map = json.loads(repo_map_text)
    except json.JSONDecodeError as exc:
        print(f"error: {repo_map_json_path} is not valid JSON ({exc}).", file=sys.stderr)
        return 1

    report = check(repo_map, md)

    if report.hard_failures:
        print(
            "error: the following references in "
            f"{guide_md_path} are fabricated or unresolved -- they do not match "
            "any scanned file, module, or import-graph symbol:",
            file=sys.stderr,
        )
        for message in report.hard_failures:
            print(f"  - {message}", file=sys.stderr)

    if report.soft_flags:
        print(f"warning: {len(report.soft_flags)} advisory flag(s) in {guide_md_path}:", file=sys.stderr)
        for message in report.soft_flags:
            print(f"  - {message}", file=sys.stderr)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_report_to_dict(report), indent=2, sort_keys=False)
    if not text.endswith("\n"):
        text += "\n"
    report_path.write_text(text, encoding="utf-8", newline="\n")

    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
