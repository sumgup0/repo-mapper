"""Resolve TypeScript import specifiers, with the standard library only.

Where the specifiers come from is not this module's concern (see
``ts_accelerator.py``). It decides where one leads from two things already in
hand: the scanned file list and the parsed ``package.json`` files. It opens
nothing, so an import can never lead to something that was not scanned.

Requirement numbers (R11, R12, ...) refer to
``docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md``.
"""

from __future__ import annotations

import posixpath
from typing import Any, NamedTuple, Optional

# TypeScript's own order: a file beats a directory's index, and .ts beats .tsx
# beats .d.ts.
_EXTENSIONS = (".ts", ".tsx", ".d.ts")

# In ES modules TypeScript imports are written with the extension of the
# compiled file, so the source is looked for first.
_SOURCE_EXTENSIONS = {
    ".js": _EXTENSIONS,
    ".jsx": (".tsx",),
    ".mjs": (".mts",),
    ".cjs": (".cts",),
}

# Directory ("" for the repository root) -> its package.json, or None when that
# file could not be read.
Packages = dict[str, Optional[dict[str, Any]]]


class Resolution(NamedTuple):
    """Where a specifier leads, in the terms of ``import_edges[]``."""

    to_path: str | None
    resolution: str
    confidence: str


class ResolveContext(NamedTuple):
    files: frozenset[str]
    packages: Packages


_UNRESOLVED = Resolution(None, "unresolved", "high")


def build_context(files: list[str], packages: Packages) -> ResolveContext:
    """Prepare what every lookup in one scan shares."""
    return ResolveContext(frozenset(files), packages)


def _join(directory: str, relative: str) -> str:
    """Join and normalize, with ``""`` for the repository root. A path that
    climbs above the root keeps its leading ``..`` and so matches no file."""
    joined = posixpath.normpath(posixpath.join(directory, relative))
    return "" if joined == "." else joined


def _find_exact(path: str, files: frozenset[str]) -> str | None:
    """Find the file a path names outright, preferring TypeScript sources."""
    stem, extension = posixpath.splitext(path)
    candidates = [stem + source for source in _SOURCE_EXTENSIONS.get(extension, ())]
    return next((candidate for candidate in [*candidates, path] if candidate in files), None)


def _find_by_search(path: str, files: frozenset[str], *, directory_only: bool = False) -> str | None:
    """Find a file by trying extensions, then the directory's index file."""
    candidates = [] if directory_only else [path + extension for extension in _EXTENSIONS]
    candidates += [posixpath.join(path, "index" + extension) for extension in _EXTENSIONS]
    return next((candidate for candidate in candidates if candidate in files), None)


def _resolve_relative(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """R11, R13. A miss is a finding about the repository, so it is confident."""
    path = _join(posixpath.dirname(from_path), specifier)
    names_directory = specifier.endswith(("/", "/.", "/..")) or specifier in (".", "..")
    found = None if names_directory else _find_exact(path, context.files)
    found = found or _find_by_search(path, context.files, directory_only=names_directory)
    return Resolution(found, "resolved", "high") if found else _UNRESOLVED


def resolve_specifier(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """Resolve one specifier, exactly as written in ``from_path``."""
    if specifier in (".", "..") or specifier.startswith(("./", "../")):
        return _resolve_relative(from_path, specifier, context)
    return _UNRESOLVED
