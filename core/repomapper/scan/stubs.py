"""Stub / placeholder detection.

Line-level heuristics for surfacing unfinished code so the rendered guide's
"Stubs / Fallbacks / Experimental" section (design doc §3 C5) reflects what is
actually in the repo rather than only what a README claims. This is
deliberately a heuristic scanner, not a static-analysis tool: false negatives
here just mean a stub goes unmentioned (annoying, not dangerous), so the bar
is "catch the common, unambiguous patterns cheaply" rather than "prove a
function body is empty via full AST analysis."

Every finding is a plain-text marker, never a value that could itself carry
sensitive content (no code snippets are echoed back) -- this module only ever
reports *that* a pattern matched and *where*, keeping it uninteresting from a
secret-leakage standpoint (that concern is ``secrets.py``'s job).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Union

from .fsutil import MAX_READ_BYTES, is_binary
from .tests_layout import is_test_dir_path, is_test_file

StrPath = Union[str, "os.PathLike[str]"]

# `raise NotImplementedError` with or without a following `(...)` call/message
# or a bare re-raise of the exception name -- both `raise NotImplementedError`
# and `raise NotImplementedError("later")` are the same signal.
_NOT_IMPLEMENTED_RE = re.compile(r"\braise\s+NotImplementedError\b")

# TODO / FIXME markers, case-insensitive, in a `#`-style comment. Matched
# anywhere a `#` introduces one of these words so `# TODO: x` and inline
# `x = 1  # todo` are both caught; the leading `#` keeps this from firing
# inside ordinary prose/strings that merely contain the word "todo".
_TODO_RE = re.compile(r"#\s*TODO\b", re.IGNORECASE)
_FIXME_RE = re.compile(r"#\s*FIXME\b", re.IGNORECASE)

# A function/class header line -- used only to recognize the line *before* a
# bare `pass`, not to parse the header itself.
_DEF_OR_CLASS_RE = re.compile(r"^\s*(def|class)\b")

# A line that is *only* `pass`, optionally with a trailing comment (e.g.
# `pass  # stub`, `pass  # TODO: implement`). This is the "simple heuristic"
# called for in the task brief -- a full AST-based "is this function body
# ONLY pass" analyzer is deliberately out of scope.
_BARE_PASS_RE = re.compile(r"^\s*pass\s*(#.*)?$")

# Filename substrings that flag a mock/fake implementation living outside a
# test path. Matched case-insensitively against the file's basename only
# (not the full path) -- a real production module named e.g.
# `src/mock_payment_gateway.py` is the exact "placeholder masquerading as
# real code" case this exists to catch; `tests/mock_helpers.py` is normal and
# excluded via the test-path check below.
_MOCK_FAKE_RE = re.compile(r"mock|fake", re.IGNORECASE)

MARKER_NOT_IMPLEMENTED = "NotImplementedError"
MARKER_TODO = "TODO"
MARKER_FIXME = "FIXME"
MARKER_PASS_STUB = "pass-stub"
MARKER_MOCK_FAKE = "mock-or-fake-in-non-test-path"


def _is_test_path(relpath: str) -> bool:
    """Return ``True`` if ``relpath`` should be treated as test code.

    Reuses the two existing test-path notions from ``tests_layout.py`` rather
    than re-deriving a third: a recognized test-directory *segment*
    (``tests``, ``test``, ``__tests__``, ``spec``) anywhere in the path
    (``is_test_dir_path``), or a filename matching
    :func:`~repomapper.scan.tests_layout.is_test_file`'s naming convention
    (``test_*.py``, ``*_test.go``, etc.). Either is sufficient -- a mock/fake
    living in either kind of test path is expected, not a finding.
    """
    return is_test_dir_path(relpath) or is_test_file(relpath)


def _line_findings(relpath: str, lines: List[str]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for idx, line in enumerate(lines):
        line_no = idx + 1
        if _NOT_IMPLEMENTED_RE.search(line):
            findings.append({"path": relpath, "line": line_no, "marker": MARKER_NOT_IMPLEMENTED})
        if _TODO_RE.search(line):
            findings.append({"path": relpath, "line": line_no, "marker": MARKER_TODO})
        if _FIXME_RE.search(line):
            findings.append({"path": relpath, "line": line_no, "marker": MARKER_FIXME})
        if _BARE_PASS_RE.match(line) and idx > 0 and _DEF_OR_CLASS_RE.match(lines[idx - 1]):
            findings.append({"path": relpath, "line": line_no, "marker": MARKER_PASS_STUB})
    return findings


def _mock_fake_finding(relpath: str) -> List[Dict[str, Any]]:
    name = Path(relpath).name
    if _MOCK_FAKE_RE.search(name) and not _is_test_path(relpath):
        return [{"path": relpath, "line": 1, "marker": MARKER_MOCK_FAKE}]
    return []


def _read_text_guarded(root: Path, relpath: str) -> Union[str, None]:
    """Read ``relpath``'s text via the shared binary/size guards.

    Mirrors ``imports_py._read_source_guarded``: returns ``None`` (never
    raises) for binary, missing, or otherwise unreadable files so a single
    bad path degrades to "no findings for this file" instead of aborting the
    whole scan.
    """
    abs_path = root / relpath
    if is_binary(abs_path):
        return None
    try:
        with open(abs_path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES)
    except OSError:
        return None
    return raw.decode("utf-8", "replace")


def find_stubs(root: StrPath, files: List[str]) -> List[Dict[str, Any]]:
    """Scan ``files`` for stub/placeholder markers.

    Args:
        root: Repository root that ``files`` are relative to.
        files: POSIX, root-relative file paths (as from
            :func:`repomapper.scan.inventory.list_files`).

    Returns:
        A list of ``{"path": relpath, "line": int, "marker": str}`` findings,
        sorted by ``(path, line)``. Each non-binary, size-guarded file
        (``fsutil`` guards -- see ``_read_text_guarded``) is scanned
        line-by-line for:

        - ``raise NotImplementedError`` -> marker ``"NotImplementedError"``
        - ``# TODO`` (case-insensitive) -> marker ``"TODO"``
        - ``# FIXME`` (case-insensitive) -> marker ``"FIXME"``
        - a line that is exactly ``pass``, optionally with a trailing
          comment, immediately following a ``def``/``class`` header line ->
          marker ``"pass-stub"``

        Independently of the line scan, a file whose *basename* contains
        ``mock``/``fake`` (case-insensitive) and whose path is **not** a
        recognized test path (see ``_is_test_path``) yields one additional
        finding at line 1 with marker ``"mock-or-fake-in-non-test-path"`` --
        the same pattern under a test directory or matching the test-file
        naming convention is expected and is not flagged.

        Missing/unreadable/binary files contribute no findings (skip, don't
        crash) -- this is expected messiness, matching every other content
        reader in the scanner.
    """
    root_path = Path(root)
    findings: List[Dict[str, Any]] = []
    for relpath in files:
        findings.extend(_mock_fake_finding(relpath))
        text = _read_text_guarded(root_path, relpath)
        if text is None:
            continue
        findings.extend(_line_findings(relpath, text.splitlines()))
    findings.sort(key=lambda finding: (finding["path"], finding["line"]))
    return findings
