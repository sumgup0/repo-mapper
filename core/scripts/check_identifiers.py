"""Validate a guide.md's claims against a scanned repo-map.json (the oracle).

This is the entry point for Milestone 8's identifier oracle: given an
already-written ``guide.md`` (Markdown source, not rendered HTML -- see
``repomapper.oracle.identifiers``'s module docstring for why the source is
sufficient) and the ``repo-map.json`` the same repo was scanned into, check
every explicit citation (``<!-- src: ... -->`` / ``<!-- why: ... -->``) and
every file/symbol-shaped Mermaid diagram node against what the scanner
actually found. A reference that resolves against none of the scanned
file paths, the reconstructed Python dotted-module namespace, or the
coarse top-level module groupings is reported as a hard failure, and so is a
``<!-- scan: ... -->`` citation that names no field of the map -- this is
the project's core anti-hallucination guard: a guide must never assert
repo structure the scan cannot back up.

Runtime code stays stdlib-only per the project conventions; only
``sys.path`` needs adjusting so ``repomapper`` (living under ``core/``, a
sibling of this ``scripts/`` directory) is importable when this file is run
directly.

Usage::

    python core/scripts/check_identifiers.py <guide.md> <repo-map.json> \\
        [--report PATH]

Exit codes are 0 (ok), 1 (hard failures found, report written), and 2
(tooling or usage error, no report written) -- see ``_EPILOG`` below for the
full contract and ``python core/scripts/check_identifiers.py --help`` for the
flag reference.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# ``repomapper`` lives under ``core/repomapper``; this script lives under
# ``core/scripts``. Insert core/ (this file's parent's parent) at the front
# of sys.path so `import repomapper` resolves the same way
# core/tests/conftest.py already makes it resolve for the test suite,
# without requiring repomapper to be pip-installed. Matches
# build_repo_map.py's / render_html.py's setup exactly.
_CORE_DIR = Path(__file__).resolve().parent.parent
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

from repomapper.artifacts import ArtifactError, refuse_link, write_text_artifact  # noqa: E402
from repomapper.oracle.identifiers import Report, check  # noqa: E402  (see sys.path setup above)
from repomapper.scan.validate import validate  # noqa: E402  (see sys.path setup above)

# Exit codes. The 1/2 split matters: "your guide is wrong" and "this tool
# could not run" are different answers, and a caller (CI, SKILL.md) that
# cannot tell them apart will treat a mistyped path or a corrupt map as a
# documentation failure. 2 is also the code argparse itself uses for a usage
# error, so every "you invoked this wrong" outcome shares one code.
_EXIT_OK = 0
_EXIT_HARD_FAILURES = 1
_EXIT_TOOLING_ERROR = 2

# How many validation errors to print before truncating. A map that is the
# wrong KIND of file (a coverage-oracle.json, say) produces one error per
# missing required key; the first few are enough to identify the problem.
_MAX_VALIDATION_ERRORS_SHOWN = 5

_EPILOG = """\
exit codes:
  0  no hard failures (a report is written; advisory soft flags may be present)
  1  hard failures found: the guide references things the scan cannot back up
     (a report is written)
  2  tooling or usage error: an unreadable file, invalid JSON, or a
     repo-map.json that fails structural validation (no report is written)

examples:
  # Check a guide against its repo-map.json, writing a report next to the guide.
  python core/scripts/check_identifiers.py path/to/guide.md path/to/repo-map.json

  # Write the report to an explicit path.
  python core/scripts/check_identifiers.py path/to/guide.md path/to/repo-map.json \\
      --report /tmp/coverage-oracle.json
"""


def _default_report_path(guide_md_path: Path) -> Path:
    """Default ``--report``: ``coverage-oracle.json`` next to the input guide.

    From the path as given, not ``resolve()``: a link must not move the report.
    """
    return Path(os.path.abspath(guide_md_path)).parent / "coverage-oracle.json"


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
        help=("Output path for the JSON coverage report. Default: coverage-oracle.json next to guide_md_path."),
    )
    return parser


def _report_to_dict(report: Report) -> dict:
    return {
        "hard_failures": report.hard_failures,
        "soft_flags": report.soft_flags,
        "ok": report.ok,
    }


def main(argv: list[str] | None = None) -> int:
    parser = _build_argument_parser()
    args = parser.parse_args(argv)

    guide_md_path: Path = args.guide_md_path
    repo_map_json_path: Path = args.repo_map_json_path
    report_path = args.report_path if args.report_path is not None else _default_report_path(guide_md_path)

    try:
        guide_source = refuse_link(guide_md_path)
        repo_map_source = refuse_link(repo_map_json_path)
    except ArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _EXIT_TOOLING_ERROR

    # "utf-8-sig" strips a leading BOM if present and behaves exactly like
    # "utf-8" otherwise. Without it, a BOM lands at the start of the first
    # line and makes that line unrecognizable to every line-anchored rule in
    # the extractor -- a BOM'd guide whose diagram opens the file had its
    # node labels silently skipped, reporting ok=true on unchecked claims.
    # UnicodeDecodeError is caught alongside OSError: a non-UTF-8 input is a
    # usage error to report, not a traceback to dump.
    try:
        md = guide_source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: could not read {guide_md_path} ({exc}).", file=sys.stderr)
        return _EXIT_TOOLING_ERROR

    try:
        repo_map_text = repo_map_source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: could not read {repo_map_json_path} ({exc}).", file=sys.stderr)
        return _EXIT_TOOLING_ERROR

    try:
        repo_map = json.loads(repo_map_text)
    except json.JSONDecodeError as exc:
        print(f"error: {repo_map_json_path} is not valid JSON ({exc}).", file=sys.stderr)
        return _EXIT_TOOLING_ERROR

    # Validate the map's structure before drawing any conclusion from it.
    # Skipping this step did not merely produce ugly tracebacks -- it
    # produced CONFIDENT WRONG ANSWERS: a detail.files that is an object
    # rather than an array iterates as its keys, so every citation in the
    # guide came back "fabricated" with no error whatsoever. Handing the
    # oracle its own coverage-oracle.json (deposited right next to
    # repo-map.json, so a one-character slip away) went the other way and
    # raised a raw KeyError.
    validation_errors = validate(repo_map)
    if validation_errors:
        print(
            f"error: {repo_map_json_path} does not look like a valid repo-map.json "
            f"({len(validation_errors)} structural problem(s)); refusing to draw any "
            "conclusion from it:",
            file=sys.stderr,
        )
        for message in validation_errors[:_MAX_VALIDATION_ERRORS_SHOWN]:
            print(f"  - {message}", file=sys.stderr)
        remaining = len(validation_errors) - _MAX_VALIDATION_ERRORS_SHOWN
        if remaining > 0:
            print(f"  ... and {remaining} more.", file=sys.stderr)
        print(
            "Generate one with: python core/scripts/build_repo_map.py <repo>",
            file=sys.stderr,
        )
        return _EXIT_TOOLING_ERROR

    report = check(repo_map, md)

    if report.hard_failures:
        print(
            "error: the following references in "
            f"{guide_md_path} are fabricated or unresolved -- they do not match "
            "any scanned file, module, import-graph symbol, or map field:",
            file=sys.stderr,
        )
        for message in report.hard_failures:
            print(f"  - {message}", file=sys.stderr)

    if report.soft_flags:
        print(f"warning: {len(report.soft_flags)} advisory flag(s) in {guide_md_path}:", file=sys.stderr)
        for message in report.soft_flags:
            print(f"  - {message}", file=sys.stderr)

    try:
        write_text_artifact(report_path, json.dumps(_report_to_dict(report), indent=2, sort_keys=False))
    except ArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _EXIT_TOOLING_ERROR

    return _EXIT_OK if report.ok else _EXIT_HARD_FAILURES


if __name__ == "__main__":
    raise SystemExit(main())
