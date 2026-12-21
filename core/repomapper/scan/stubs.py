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
from collections import Counter
from pathlib import Path
from typing import Any, Union

from .fsutil import MAX_READ_BYTES, is_binary
from .languages import OTHER, detect_language
from .tests_layout import is_test_dir_path, is_test_file

StrPath = Union[str, "os.PathLike[str]"]

# `raise NotImplementedError` with or without a following `(...)` call/message
# or a bare re-raise of the exception name -- both `raise NotImplementedError`
# and `raise NotImplementedError("later")` are the same signal.
_NOT_IMPLEMENTED_RE = re.compile(r"\braise\s+NotImplementedError\b")

# TODO / FIXME markers, case-insensitive, as the first word of a comment.
# Matched anywhere a comment opener introduces one of these words so `# TODO: x`
# and inline `x = 1  # todo` are both caught; requiring the opener keeps this
# from firing inside ordinary prose/strings that merely contain the word "todo".
#
# The opener depends on the language, because each style is code in another:
# `//` divides in Python, `#todo` is a private field in TypeScript.
_HASH = r"#"
# `//` also covers `///` through its last two slashes; written that way because
# `//[/!]*` takes quadratic time on a long line of slashes. Not after a colon,
# which would be a URL. A block comment's own lines start with a star, and the
# space after it is required because `*todo = x` writes through a pointer.
_SLASH = r"(?<!:)//!?|/\*{1,2}!?|^\s*\*\s"


def _marker_patterns(opener: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """One pattern per marker word. ``@todo`` is the documentation-tool form."""
    return tuple((word, re.compile(rf"(?:{opener})\s*@?{word}\b", re.IGNORECASE)) for word in ("TODO", "FIXME"))


_HASH_PATTERNS = _marker_patterns(_HASH)
_SLASH_PATTERNS = _marker_patterns(_SLASH)
_BOTH_PATTERNS = _marker_patterns(f"{_HASH}|{_SLASH}")

_SLASH_LANGUAGES = frozenset(
    {"javascript", "typescript", "go", "rust", "java", "csharp", "kotlin", "swift", "c", "cpp"}
)
# Types ``languages.py`` calls "other" whose comments are known all the same.
_SLASH_EXTENSIONS = frozenset({"mjs", "cjs", "mts", "cts", "vue", "svelte", "astro", "css", "scss", "less"})
# Text without code comments, so not reading them for one is not a gap.
_NOT_CODE_EXTENSIONS = frozenset({"csv", "lock", "log", "tsv", "txt"})
_PLAIN_EXTENSION_RE = re.compile(r"[a-z0-9_+-]{1,12}")
_MAX_TYPES_NAMED = 10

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


def _extension(relpath: str) -> str:
    return Path(relpath).suffix[1:].lower()


def _comment_patterns(relpath: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The marker patterns for the comment style of ``relpath``. ``#`` is the
    fallback, as it was for every file before the styles were told apart."""
    language = detect_language(relpath)
    if language == "php":
        return _BOTH_PATTERNS
    if language in _SLASH_LANGUAGES or _extension(relpath) in _SLASH_EXTENSIONS:
        return _SLASH_PATTERNS
    return _HASH_PATTERNS


def _line_findings(relpath: str, lines: list[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    patterns = _comment_patterns(relpath)
    for idx, line in enumerate(lines):
        line_no = idx + 1
        if _NOT_IMPLEMENTED_RE.search(line):
            findings.append({"path": relpath, "line": line_no, "marker": MARKER_NOT_IMPLEMENTED})
        for marker, pattern in patterns:
            if pattern.search(line):
                findings.append({"path": relpath, "line": line_no, "marker": marker})
        if _BARE_PASS_RE.match(line) and idx > 0 and _DEF_OR_CLASS_RE.match(lines[idx - 1]):
            findings.append({"path": relpath, "line": line_no, "marker": MARKER_PASS_STUB})
    return findings


def _mock_fake_finding(relpath: str) -> list[dict[str, Any]]:
    name = Path(relpath).name
    if _MOCK_FAKE_RE.search(name) and not _is_test_path(relpath):
        return [{"path": relpath, "line": 1, "marker": MARKER_MOCK_FAKE}]
    return []


def _read_text_guarded(root: Path, relpath: str) -> str | None:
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


def find_stubs(root: StrPath, files: list[str]) -> list[dict[str, Any]]:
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
        - ``TODO`` first in a comment (case-insensitive) -> marker ``"TODO"``
        - ``FIXME`` first in a comment (case-insensitive) -> marker ``"FIXME"``
        - a line that is exactly ``pass``, optionally with a trailing
          comment, immediately following a ``def``/``class`` header line ->
          marker ``"pass-stub"``

        Which comment style is read depends on the language (see
        ``_comment_patterns``); ``stub_coverage_warnings`` names the file types
        whose style is not known.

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
    findings: list[dict[str, Any]] = []
    for relpath in files:
        findings.extend(_mock_fake_finding(relpath))
        text = _read_text_guarded(root_path, relpath)
        if text is None:
            continue
        findings.extend(_line_findings(relpath, text.splitlines()))
    findings.sort(key=lambda finding: (finding["path"], finding["line"]))
    return findings


def stub_coverage_warnings(root: StrPath, files: list[str]) -> list[str]:
    """Name the file types whose comment style the scan does not know, so a
    count of 0 is not read as "nothing unfinished there".

    Works from what is *not* recognized rather than from a list of known gaps,
    so a language nobody thought of is still reported. At most
    ``_MAX_TYPES_NAMED`` types are named, most files first; an extension that
    is not plain letters and digits is counted only, because the scanned
    repository chooses it and the guide author reads the warning. Files without
    an extension, and binary or unreadable ones, are not counted.
    """
    root_path = Path(root)
    unread: Counter[str] = Counter()
    for relpath in files:
        extension = _extension(relpath)
        if not extension or extension in _SLASH_EXTENSIONS or extension in _NOT_CODE_EXTENSIONS:
            continue
        if detect_language(relpath) == OTHER and not is_binary(root_path / relpath):
            unread[extension] += 1
    if not unread:
        return []
    ranked = sorted(unread.items(), key=lambda item: (-item[1], item[0]))
    named = [f".{extension} ({count})" for extension, count in ranked if _PLAIN_EXTENSION_RE.fullmatch(extension)]
    named = named[:_MAX_TYPES_NAMED]
    if len(named) < len(unread):
        named.append(f"and {len(unread) - len(named)} more type(s)")
    return [
        f"TODO and FIXME looked for only after # in {sum(unread.values())} file(s) "
        f"of unrecognized types: {', '.join(named)}"
    ]
