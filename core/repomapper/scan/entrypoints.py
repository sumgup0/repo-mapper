"""Entrypoint detection heuristics.

Finds files that plausibly serve as a program's entrypoint and records why:
a Python ``__main__`` guard, an npm ``bin``/``scripts.start`` declaration, a
Cargo binary target (see ``cargo.py``), a Dockerfile ``CMD``/``ENTRYPOINT``,
or — as a last resort — a well-known filename convention (``main.py``,
``app.py``, etc.) with no content evidence at all.

These are text heuristics, with one exception: a ``__main__`` guard found by
text is confirmed against the parsed file. Text alone cannot tell a guard from
one quoted in a comment, a docstring or a test fixture. On this repository two
of the six reported guards were such quotations (2026-12-22).

Deduplication: a file can only appear once in the result, keyed by path. When
multiple heuristics apply to the same path, content evidence (main-guard,
manifest field, Dockerfile instruction) always wins over the filename-only
fallback — a file named ``main.py`` that also contains a ``__main__`` guard
should report the guard, not "filename convention," since the guard is
strictly more informative.
"""

from __future__ import annotations

import ast
import os
import re
import warnings
from pathlib import Path
from typing import Any, Union

from .cargo import find_cargo_binaries, read_manifests
from .fsutil import MAX_READ_BYTES, is_binary
from .manifests import parse_manifest
from .npm import read_package_json

StrPath = Union[str, "os.PathLike[str]"]

# Matches Python's `if __name__ == "__main__":` idiom, tolerating single or
# double quotes and incidental whitespace around `==`. This is only the first
# step: it picks the few files worth parsing, and _has_main_guard decides.
_MAIN_GUARD_RE = re.compile(r"""if\s+__name__\s*==\s*["']__main__["']\s*:""")

# Dockerfile instructions are case-insensitive per the Dockerfile spec, but
# by convention are almost always uppercase; match case-insensitively at the
# start of a line to be robust either way. The indent is spaces and tabs only:
# "\s*" crossed line breaks, so in a file of blank lines every line was a start
# that scanned the rest (0.48 s at 16 KB, about two hours at 2 MB, 2026-12-22).
_DOCKER_CMD_RE = re.compile(r"^[ \t]*CMD\b", re.IGNORECASE | re.MULTILINE)
_DOCKER_ENTRYPOINT_RE = re.compile(r"^[ \t]*ENTRYPOINT\b", re.IGNORECASE | re.MULTILINE)

# Filename -> kind for files that are entrypoints "by convention" even with
# no content evidence. Used only when no stronger (content-based) signal
# already claimed the path.
#
# - main.py / index.js: the generic language-idiomatic script/module
#   entrypoint (Node's traditional package entry, Python's ad hoc "run this"
#   file).
# - app.py: strongly associated with Python web-app entrypoints (Flask,
#   FastAPI conventionally name their application object/module this way),
#   so it is treated as a server entrypoint rather than a generic "main".
# - manage.py / cli.py: command-dispatch entrypoints (manage.py is Django's
#   CLI dispatcher by convention; cli.py names itself).
# - server.py: self-describing server entrypoint.
#
# NOTE for anyone adding a new kind here: only "main"/"cli"/"server" are
# valid -- validate.py's _VALID_ENTRYPOINT_KINDS and the JSON schema both
# enforce exactly this set. A fourth kind, "build" (e.g. for Makefile/CI
# entrypoints), was sketched in an early design draft but deliberately
# descoped before anything here or in validate.py implemented it -- it was
# never "forgotten," so don't reintroduce the literal string "build" without
# also updating validate.py and core/schema/repo-map.schema.json in the same
# change.
_FILENAME_KIND: dict[str, str] = {
    "main.py": "main",
    "app.py": "server",
    "manage.py": "cli",
    "cli.py": "cli",
    "server.py": "server",
    "index.js": "main",
}


def _read_text_guarded(root: Path, relpath: str) -> str:
    """Read a file's text via the shared binary/size guards, or "" if skipped."""
    abs_path = root / relpath
    if is_binary(abs_path):
        return ""
    try:
        with open(abs_path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES)
    except OSError:
        return ""
    return raw.decode("utf-8", "replace")


_parse_python = ast.parse  # module-level, so tests can replace it


def _is_main_guard(node: ast.AST) -> bool:
    """Whether ``node`` is an ``if`` or ``elif`` testing ``__name__ == "__main__"``."""
    match node:
        case ast.If(
            test=ast.Compare(
                left=ast.Name(id="__name__"),
                ops=[ast.Eq()],
                comparators=[ast.Constant(value="__main__")],
            )
        ):
            return True
    return False


def _has_main_guard(source: str) -> bool | None:
    """Whether ``source`` has a guard in its code, or ``None`` if it cannot be parsed."""
    try:
        with warnings.catch_warnings():
            # The import scan parses this file too, and prints any warning once.
            warnings.simplefilter("ignore")
            tree = _parse_python(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        # Scanned code is untrusted; see "Hostile source" in imports_py.py.
        return None
    return any(_is_main_guard(node) for node in ast.walk(tree))


def _detect_python_main_guard(root: Path, relpath: str) -> dict[str, Any]:
    if not relpath.endswith(".py"):
        return {}
    # ast.parse calls a leading byte order mark a syntax error; Python does not.
    text = _read_text_guarded(root, relpath).removeprefix("\ufeff")
    if not _MAIN_GUARD_RE.search(text):
        return {}
    confirmed = _has_main_guard(text)
    if confirmed is False:
        return {}
    if confirmed is None:
        # Often a Python 2 script, whose guard is real. Keep it, and say how it was found.
        evidence = "__main__ guard (text match, file could not be parsed)"
    else:
        evidence = '__main__ guard (if __name__ == "__main__")'
    return {"path": relpath, "kind": "main", "evidence": evidence}


def _detect_package_json(root: Path, relpath: str) -> dict[str, Any]:
    if Path(relpath).name != "package.json":
        return {}
    manifest = parse_manifest(root, relpath)
    if manifest.get("ecosystem") != "npm":
        return {}
    # Re-read the raw fields parse_manifest doesn't surface (bin, scripts.start)
    # directly from the manifest text, since parse_manifest's declared shape
    # only exposes dependencies/scripts-as-a-whole, not individual script names.
    data = read_package_json(root, relpath)
    if data is None:
        return {}
    has_bin = bool(data.get("bin"))
    scripts = data.get("scripts")
    has_start = isinstance(scripts, dict) and bool(scripts.get("start"))
    # bin (a declared, installable executable) is a stronger, more specific
    # signal than the scripts.start convention (which many non-CLI apps also
    # define for local dev), so bin wins when both are present.
    if has_bin:
        return {"path": relpath, "kind": "cli", "evidence": "package.json bin field"}
    if has_start:
        return {
            "path": relpath,
            "kind": "server",
            "evidence": "package.json scripts.start",
        }
    return {}


def _detect_dockerfile(root: Path, relpath: str) -> dict[str, Any]:
    if Path(relpath).name != "Dockerfile":
        return {}
    text = _read_text_guarded(root, relpath)
    # CMD and ENTRYPOINT are equally valid ways to declare what a container
    # runs; report whichever appears (CMD checked first only for evidence
    # wording when both are present, since ENTRYPOINT + CMD together are
    # commonly used with ENTRYPOINT as the fixed binary and CMD as default
    # args -- either is legitimate "server" evidence).
    if _DOCKER_ENTRYPOINT_RE.search(text):
        return {"path": relpath, "kind": "server", "evidence": "Dockerfile ENTRYPOINT"}
    if _DOCKER_CMD_RE.search(text):
        return {"path": relpath, "kind": "server", "evidence": "Dockerfile CMD"}
    return {}


def _detect_filename_convention(relpath: str) -> dict[str, Any]:
    name = Path(relpath).name
    kind = _FILENAME_KIND.get(name)
    if kind is None:
        return {}
    return {"path": relpath, "kind": kind, "evidence": "filename convention"}


def find_entrypoints(root: StrPath, files: list[str]) -> list[dict[str, Any]]:
    """Detect probable entrypoints among ``files`` and report the evidence.

    Each result is ``{"path", "kind", "evidence"}`` with ``kind`` one of
    ``"main"``, ``"cli"``, ``"server"``. Content-based heuristics (Python
    ``__main__`` guard, ``package.json`` ``bin``/``scripts.start``,
    Dockerfile ``CMD``/``ENTRYPOINT``, Cargo binary targets) are checked
    first; a well-known
    filename (see ``_FILENAME_KIND``) is only used as a fallback when no
    content evidence was found for that path, so a file is never reported
    twice and content evidence always wins when both apply. Results are
    deduplicated by path and sorted by path.
    """
    root_path = Path(root)
    by_path: dict[str, dict[str, Any]] = {}

    for relpath in files:
        entry = (
            _detect_python_main_guard(root_path, relpath)
            or _detect_package_json(root_path, relpath)
            or _detect_dockerfile(root_path, relpath)
        )
        if entry:
            by_path[relpath] = entry

    # Cargo targets need every manifest at once: a package's workspace is
    # declared in another file.
    for entry in find_cargo_binaries(files, read_manifests(root_path, files)):
        by_path.setdefault(entry["path"], entry)

    for relpath in files:
        if relpath in by_path:
            continue  # content evidence already claimed this path
        entry = _detect_filename_convention(relpath)
        if entry:
            by_path[relpath] = entry

    return [by_path[path] for path in sorted(by_path)]
