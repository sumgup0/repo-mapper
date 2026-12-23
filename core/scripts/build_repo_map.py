"""Build the deterministic ``repo-map.json`` ground-truth oracle for a repo.

This is the actual entry point users and ``SKILL.md`` invoke (design doc
§5): resolve the repo/ref, run the full scan (``repomapper.scan.assemble``),
and write a schema-shaped ``repo-map.json``. Runtime code stays stdlib-only
per the project conventions; only ``sys.path`` needs adjusting so
``repomapper`` (living under ``core/``, a sibling of this ``scripts/``
directory) is importable when this file is run directly.

Usage::

    python core/scripts/build_repo_map.py [repo] [--ref REF] [--out PATH]
        [--plain-dir] [--max-tokens N] [--dry-run]

See ``python core/scripts/build_repo_map.py --help`` for the full flag
reference and worked examples (the ``_EPILOG`` constant below, shown as the
CLI's own ``--help`` epilog).
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys

# timezone.utc, not UTC: this line runs before the version check in repomapper,
# and UTC does not exist on the old Pythons that check must reach to refuse.
from datetime import datetime, timezone
from pathlib import Path

# ``repomapper`` lives under ``core/repomapper``; this script lives under
# ``core/scripts``. Insert core/ (this file's parent's parent) at the front
# of sys.path so `import repomapper` resolves the same way
# core/tests/conftest.py already makes it resolve for the test suite,
# without requiring repomapper to be pip-installed.
_CORE_DIR = Path(__file__).resolve().parent.parent
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

from repomapper.artifacts import ArtifactError, write_text_artifact  # noqa: E402  (see sys.path setup above)
from repomapper.scan.assemble import build_map  # noqa: E402
from repomapper.scan.gitcmd import GitNotFoundError, run_git  # noqa: E402
from repomapper.scan.imports_ts import LANGUAGES  # noqa: E402
from repomapper.scan.inventory import GitInventoryError, GitUnavailableError  # noqa: E402
from repomapper.scan.ts_accelerator import detect_ts_accelerator  # noqa: E402
from repomapper.scan.validate import validate  # noqa: E402

SCHEMA_VERSION = "1.3"
DEFAULT_MAX_TOKENS = 120_000
_PLACEHOLDER_REF = "HEAD"

_EPILOG = """\
examples:
  # Scan the current directory at its current HEAD, write to the default
  # artifacts/repo-guide/<repo-name>-<ref>/repo-map.json location.
  python core/scripts/build_repo_map.py .

  # Scan another repo, label the result v1.2.3, and write to an explicit path.
  # Check v1.2.3 out first: the scan reads the files on disk.
  python core/scripts/build_repo_map.py /path/to/repo --ref v1.2.3 \\
      --out /tmp/repo-map.json

  # Scan a plain directory that is not a git repository at all.
  python core/scripts/build_repo_map.py /path/to/dir --plain-dir

  # Preview the resolved output path without writing anything.
  python core/scripts/build_repo_map.py . --dry-run
"""


def _resolve_ref(root: Path, requested_ref: str | None, *, plain_dir: bool) -> str:
    """Resolve the git ref this scan represents.

    If the caller passed ``--ref`` explicitly, that value is used verbatim
    (the user knows what they asked for). Otherwise: in git mode, resolve
    the repo's current HEAD via ``git -C <root> rev-parse HEAD``; if that
    fails for any reason (not a repo, git not on PATH, detached weirdness)
    or ``plain_dir`` is set (where a git ref is not even a meaningful
    concept), fall back to the placeholder ``"HEAD"`` string per the task
    brief -- this is a label in the output, not something the scan uses to
    check out or diff anything (``build_detail`` always reads the working
    tree as it stands), so a placeholder is honest rather than misleading:
    it says "whatever was on disk," which is exactly what was scanned.

    Note: this function's own git-repo-detection here is NOT the authoritative
    "is this actually a git repo" check -- it only affects the ref *label*.
    The real, user-facing failure for "not a git repo without --plain-dir" is
    raised later and separately, by ``list_files``'s ``GitInventoryError``
    inside ``build_detail``. These two checks are independent by design (this
    one degrades silently to a placeholder; that one raises), so if either's
    swallow/raise behavior ever changes, re-verify the CLI's error-reporting
    story end-to-end rather than assuming the other one still covers it.
    """
    if requested_ref is not None:
        return requested_ref
    if plain_dir:
        return _PLACEHOLDER_REF
    try:
        proc = run_git(root, ["rev-parse", "HEAD"], timeout=30)
    except (GitNotFoundError, OSError, subprocess.TimeoutExpired):
        return _PLACEHOLDER_REF
    if proc.returncode != 0:
        return _PLACEHOLDER_REF
    return proc.stdout.decode("utf-8", "replace").strip() or _PLACEHOLDER_REF


# Recorded as tool_versions.git for a --plain-dir scan: git was not merely
# unavailable ("unknown"), it was never consulted.
_PLAIN_DIR_GIT_VERSION = "unused (plain-dir mode)"


def _git_version(root: Path) -> str:
    """Best-effort ``git --version`` string, or ``"unknown"`` if unavailable.

    ``root`` is the scan root, which the git lookup must never pick git from.
    """
    try:
        proc = run_git(root, ["--version"], in_repo=False, timeout=30)
    except (GitNotFoundError, OSError, subprocess.TimeoutExpired):
        return "unknown"
    if proc.returncode != 0:
        return "unknown"
    return proc.stdout.decode("utf-8", "replace").strip() or "unknown"


def _default_out_path(root: Path, ref: str) -> Path:
    """The default ``--out`` location: ``artifacts/repo-guide/<repo-name>-<ref>/repo-map.json``.

    ``<repo-name>`` is ``root``'s resolved directory name; ``<ref>`` is the
    resolved ref from ``_resolve_ref`` (a full SHA by default). In both, every
    character outside ``[A-Za-z0-9._-]`` becomes ``-`` for this directory name
    only, so a ref such as ``release:1`` or ``../../x`` cannot fail on Windows or
    leave ``artifacts/``; the map still records the ref as given. Rooted under
    the *current working directory*'s
    ``artifacts/`` (matching the repo's own convention of an untracked,
    gitignored ``artifacts/`` directory for generated output -- see
    ``.gitignore``), not under the scanned repo itself, since the scanned
    repo may be read-only, unrelated to this tool, or simply not the place
    generated tool output should land.
    """
    repo_name = _safe_name_part(Path(root).resolve().name)
    return Path("artifacts") / "repo-guide" / f"{repo_name}-{_safe_name_part(ref)}" / "repo-map.json"


_UNSAFE_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9._-]")


def _safe_name_part(value: str) -> str:
    cleaned = _UNSAFE_NAME_CHARACTERS.sub("-", value)
    return "-" if cleaned in ("", ".", "..") else cleaned


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_repo_map.py",
        description=(
            "Build the deterministic repo-map.json ground-truth oracle for a "
            "repository: a stdlib-only, schema-shaped scan covering files, "
            "languages, manifests, entrypoints, the import graph of Python "
            "and, with an optional parser, TypeScript and JavaScript, Cargo "
            "package dependencies, stubs, and redacted secrets."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "repo",
        nargs="?",
        default=".",
        help="Path to the repository to scan (default: current directory).",
    )
    parser.add_argument(
        "--ref",
        default=None,
        help=(
            "Label for the git ref this scan represents, recorded as-is in the "
            "output. It checks nothing out: the files on disk are scanned. "
            "Default: the repo's current HEAD (via `git rev-parse HEAD`), "
            'or the placeholder "HEAD" if that cannot be resolved (e.g. '
            "--plain-dir mode)."
        ),
    )
    parser.add_argument(
        "--out",
        default=None,
        type=Path,
        help=("Output path for repo-map.json. Default: artifacts/repo-guide/<repo-name>-<ref>/repo-map.json"),
    )
    parser.add_argument(
        "--plain-dir",
        action="store_true",
        help=(
            "Scan a plain directory instead of a git repository: walks the "
            "filesystem and makes no git calls at all. Required when `repo` "
            "is not a git repository."
        ),
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=(
            "Token ceiling for the detail tier; the map is progressively "
            f"pruned (see pruning_notes in the output) if it would exceed "
            f"this. Default: {DEFAULT_MAX_TOKENS}."
        ),
    )
    parser.add_argument(
        "--no-accelerators",
        action="store_true",
        help=(
            "Do not use optional installed parsers. Without this, TypeScript "
            "and JavaScript imports are extracted when tested versions of tree-sitter and "
            "tree-sitter-typescript are installed."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved output path without scanning or writing anything.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_argument_parser()
    args = parser.parse_args(argv)

    root = Path(args.repo)
    # Checked before any git call: a missing root otherwise scans as an empty
    # map and exits 0.
    if not root.is_dir():
        print(f"error: {root} is not a directory.", file=sys.stderr)
        return 1
    ref = _resolve_ref(root, args.ref, plain_dir=args.plain_dir)
    out_path = args.out if args.out is not None else _default_out_path(root, ref)

    if args.dry_run:
        print(str(out_path))
        return 0

    if args.no_accelerators:
        accelerator, unavailable = None, "disabled by --no-accelerators"
    else:
        accelerator, unavailable = detect_ts_accelerator()

    try:
        result = build_map(
            root,
            ref,
            max_tokens=args.max_tokens,
            plain_dir=args.plain_dir,
            ts_accelerator=accelerator,
            ts_unavailable=unavailable,
        )
    except GitUnavailableError as exc:
        print(
            f"error: git could not be run ({exc}).\n"
            "Install git or put it on PATH, or pass --plain-dir to scan the directory without git.",
            file=sys.stderr,
        )
        return 1
    except GitInventoryError as exc:
        print(
            f"error: {root} does not look like a git repository ({exc}).\n"
            "If you intended to scan a plain directory (not a git repo), "
            "pass --plain-dir to disable git-based file discovery.",
            file=sys.stderr,
        )
        return 1

    parsed = not set(LANGUAGES).isdisjoint(result["detail"]["languages"])
    repo_map = {
        "schema_version": SCHEMA_VERSION,
        "repo_root": str(Path(root).resolve()),
        "git_ref": ref,
        "generated_at": datetime.now(timezone.utc).isoformat(),  # noqa: UP017
        "tool_versions": {
            "python": platform.python_version(),
            # tool_versions records what the OUTPUT actually depended on, so
            # --plain-dir (which makes no git calls at all) must not report a
            # git version merely because git happens to be installed on the
            # machine that ran the scan.
            "git": _PLAIN_DIR_GIT_VERSION if args.plain_dir else _git_version(root),
            # Same rule: installed but unused must not be reported.
            **(accelerator.versions if accelerator and parsed else {}),
        },
        "truncation_applied": result["truncation_applied"],
        "pruning_notes": result["pruning_notes"],
        "summary": result["summary"],
        "detail": result["detail"],
    }

    validation_errors = validate(repo_map)
    if validation_errors:
        print(
            "error: the assembled repo-map failed validation; refusing to write "
            f"{out_path} (this indicates a bug in the scanner, not your repo):",
            file=sys.stderr,
        )
        for message in validation_errors:
            print(f"  - {message}", file=sys.stderr)
        return 1

    try:
        write_text_artifact(out_path, json.dumps(repo_map, indent=2, sort_keys=False))
    except ArtifactError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
