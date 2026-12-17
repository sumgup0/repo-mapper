"""Entrypoint detection heuristics.

Finds files that plausibly serve as a program's entrypoint and records why:
a Python ``__main__`` guard, an npm ``bin``/``scripts.start`` declaration, a
Cargo binary target (see ``cargo.py``), a Dockerfile ``CMD``/``ENTRYPOINT``,
or — as a last resort — a well-known filename convention (``main.py``,
``app.py``, etc.) with no content evidence at all.

This is deliberately a *text/regex* heuristic layer, not the AST-based import
analysis reserved for Milestone 3: the goal here is "does this file look like
where execution starts," which a simple, robust text check answers well
enough, while a full AST walk would be overkill for a single idiom check and
would not extend to non-Python entrypoints (package.json, Dockerfile) anyway.

Deduplication: a file can only appear once in the result, keyed by path. When
multiple heuristics apply to the same path, content evidence (main-guard,
manifest field, Dockerfile instruction) always wins over the filename-only
fallback — a file named ``main.py`` that also contains a ``__main__`` guard
should report the guard, not "filename convention," since the guard is
strictly more informative.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Union

from .cargo import MANIFEST_NAME, find_cargo_binaries
from .fsutil import MAX_READ_BYTES, is_binary
from .manifests import parse_manifest

StrPath = Union[str, "os.PathLike[str]"]

# Matches Python's `if __name__ == "__main__":` idiom, tolerating single or
# double quotes and incidental whitespace around `==`. Deliberately a plain
# regex, not an AST check (see module docstring) — this idiom is written in
# only a handful of equivalent textual forms in practice.
_MAIN_GUARD_RE = re.compile(r"""if\s+__name__\s*==\s*["']__main__["']\s*:""")

# Dockerfile instructions are case-insensitive per the Dockerfile spec, but
# by convention are almost always uppercase; match case-insensitively at the
# start of a line to be robust either way.
_DOCKER_CMD_RE = re.compile(r"^\s*CMD\b", re.IGNORECASE | re.MULTILINE)
_DOCKER_ENTRYPOINT_RE = re.compile(r"^\s*ENTRYPOINT\b", re.IGNORECASE | re.MULTILINE)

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


def _detect_python_main_guard(root: Path, relpath: str) -> dict[str, Any]:
    if not relpath.endswith(".py"):
        return {}
    text = _read_text_guarded(root, relpath)
    if _MAIN_GUARD_RE.search(text):
        return {
            "path": relpath,
            "kind": "main",
            "evidence": '__main__ guard (if __name__ == "__main__")',
        }
    return {}


def _detect_package_json(root: Path, relpath: str) -> dict[str, Any]:
    if Path(relpath).name != "package.json":
        return {}
    manifest = parse_manifest(root, relpath)
    if manifest.get("ecosystem") != "npm":
        return {}
    # Re-read the raw fields parse_manifest doesn't surface (bin, scripts.start)
    # directly from the manifest text, since parse_manifest's declared shape
    # only exposes dependencies/scripts-as-a-whole, not individual script names.
    text = _read_text_guarded(root, relpath)
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(data, dict):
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
    cargo_texts = {path: _read_text_guarded(root_path, path) for path in files if Path(path).name == MANIFEST_NAME}
    for entry in find_cargo_binaries(files, cargo_texts):
        by_path.setdefault(entry["path"], entry)

    for relpath in files:
        if relpath in by_path:
            continue  # content evidence already claimed this path
        entry = _detect_filename_convention(relpath)
        if entry:
            by_path[relpath] = entry

    return [by_path[path] for path in sorted(by_path)]
