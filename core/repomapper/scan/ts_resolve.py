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
import re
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

# Node's built-in modules that can be imported without the node: prefix, from
# module.builtinModules in Node 24.22.1 (2026-12-17), without the private
# underscore names. Newer ones such as node:test exist only with the prefix.
# fmt: off
NODE_BUILTINS = frozenset({
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto", "dgram",
    "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2", "https", "inspector", "module",
    "net", "os", "path", "perf_hooks", "process", "punycode", "querystring", "readline", "repl", "stream",
    "string_decoder", "sys", "timers", "tls", "trace_events", "tty", "url", "util", "v8", "vm", "wasi",
    "worker_threads", "zlib",
})
# fmt: on

# What npm accepts as a package name, with an optional scope. A bare specifier
# that does not start with one can only be an alias set up in a build tool.
_PACKAGE_NAME_RE = re.compile(r"(?:@[A-Za-z0-9-][A-Za-z0-9._-]*/)?[A-Za-z0-9-][A-Za-z0-9._-]*")

# Limits on one package.json "imports" field. Real ones stay far below them, and
# past them a hostile file could make every lookup slow or its result huge. An
# entry over a limit is left unresolved.
_MAX_IMPORT_PATTERNS = 100
_MAX_IMPORT_BRANCHES = 20
_MAX_IMPORT_TARGET_LENGTH = 200

# Directory ("" for the repository root) -> its package.json, or None when that
# file could not be read.
Packages = dict[str, Optional[dict[str, Any]]]


class Resolution(NamedTuple):
    """Where a specifier leads, in the terms of ``import_edges[]``."""

    to_path: str | None
    resolution: str
    confidence: str
    reason: str = ""  # "workspace" or "alias" when R19 applies


class ResolveContext(NamedTuple):
    files: frozenset[str]
    packages: Packages
    names: frozenset[str]
    declared: frozenset[str]


_UNRESOLVED = Resolution(None, "unresolved", "high")


def build_context(files: list[str], packages: Packages) -> ResolveContext:
    """Prepare what every lookup in one scan shares."""
    names: set[str] = set()
    declared: set[str] = set()
    for data in packages.values():
        if data is None:
            continue
        if isinstance(data.get("name"), str):
            names.add(data["name"])
        for key in ("dependencies", "devDependencies"):
            if isinstance(data.get(key), dict):
                declared.update(data[key])
    return ResolveContext(frozenset(files), packages, frozenset(names), frozenset(declared))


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


def _resolve_bare(specifier: str, context: ResolveContext) -> Resolution:
    """R12, R19. Say what kind of thing a package specifier names. None of them
    is followed to a file in this version."""
    package = "/".join(specifier.split("/", 2)[: 2 if specifier.startswith("@") else 1])
    if specifier.startswith("node:") or package in NODE_BUILTINS:
        return Resolution(None, "external", "high")
    # Before the dependency check: a workspace package is usually declared as a
    # dependency too, but it is this repository's own code.
    if package in context.names:
        return Resolution(None, "unresolved", "low", "workspace")
    if not _PACKAGE_NAME_RE.fullmatch(package):
        return Resolution(None, "unresolved", "low", "alias")
    return Resolution(None, "third_party", "high") if package in context.declared else _UNRESOLVED


def _match_import_entry(specifier: str, imports: dict[str, Any]) -> tuple[Any, str]:
    """Find the ``imports`` entry Node would use, as ``(target, text matched by
    the *)``. An exact key wins, then the longest text before the ``*``."""
    if specifier in imports and "*" not in specifier:
        return imports[specifier], ""
    patterns = [key for key in imports if key.count("*") == 1]
    if len(patterns) > _MAX_IMPORT_PATTERNS:
        return None, ""
    best = ""
    for key in patterns:
        before, after = key.split("*")
        matches = len(specifier) >= len(key) and specifier.startswith(before) and specifier.endswith(after)
        if matches and (key.index("*"), len(key)) > (best.find("*"), len(best)):
            best = key
    if not best:
        return None, ""
    before, after = best.split("*")
    return imports[best], specifier[len(before) : len(specifier) - len(after)]


def _import_targets(entry: Any) -> list[str]:
    """Flatten a target into the paths its conditions can lead to. Empty when
    any branch is not a plain target, since the outcome would then depend on the
    environment."""
    targets: list[str] = []
    pending = [entry]
    visited = 0
    while pending:
        value = pending.pop()
        visited += 1
        if visited + len(pending) > _MAX_IMPORT_BRANCHES:
            return []
        if isinstance(value, dict) and value:
            pending.extend(value.values())
        elif isinstance(value, str) and len(value) <= _MAX_IMPORT_TARGET_LENGTH:
            targets.append(value)
        else:
            return []
    return targets


def _resolve_import_target(target: str, package_dir: str, context: ResolveContext) -> Resolution:
    if target.startswith("#"):
        return _UNRESOLVED  # Node does not follow one entry to another
    if not target.startswith("./"):
        return _resolve_bare(target, context)
    # Node refuses these segments, which also keeps the path in the package.
    if not {"", ".", "..", "node_modules"}.isdisjoint(target[2:].split("/")):
        return _UNRESOLVED
    path = _join(package_dir, target)
    found = _find_exact(path, context.files)
    if found:
        return Resolution(found, "resolved", "high")
    # Node would stop here. Bundlers go on to search, so the target is likely
    # but not certain.
    found = _find_by_search(path, context.files)
    return Resolution(found, "resolved", "low") if found else _UNRESOLVED


def _resolve_package_import(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """R18. Resolve ``#name`` through the nearest ``package.json``, as Node does."""
    directory = posixpath.dirname(from_path)
    while directory and directory not in context.packages:
        directory = posixpath.dirname(directory)
    imports = (context.packages.get(directory) or {}).get("imports")
    if not isinstance(imports, dict):
        return _UNRESOLVED

    entry, matched = _match_import_entry(specifier, imports)
    results = {
        _resolve_import_target(target.replace("*", matched), directory, context) for target in _import_targets(entry)
    }
    if len(results) == 1:
        return results.pop()
    paths = {result.to_path for result in results}
    if len(paths) == 1 and None not in paths:
        return Resolution(paths.pop(), "resolved", "low")  # same file, not equally sure
    return _UNRESOLVED


def resolve_specifier(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """Resolve one specifier, exactly as written in ``from_path``."""
    if specifier in (".", "..") or specifier.startswith(("./", "../")):
        return _resolve_relative(from_path, specifier, context)
    if specifier.startswith("#"):
        return _resolve_package_import(from_path, specifier, context)
    return _resolve_bare(specifier, context)
