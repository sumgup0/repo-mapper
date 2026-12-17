"""Cargo target discovery: which scanned files are Rust binaries.

Follows Cargo's own documented rules for finding binary targets rather than
guessing from filenames, and reads manifests with the stdlib TOML parser only.
Nothing here touches the filesystem: callers pass the scanned file list and the
manifest text, so a ``path`` in a manifest can only ever match a file that was
already scanned.

Where a manifest could not be parsed (``tomllib`` is missing below Python 3.11,
or the file is malformed), ``[[bin]]`` tables are unreadable, so only Cargo's
default binary locations are reported and the evidence says the manifest was
not parsed. A binary at a custom path is then missing rather than guessed.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from fnmatch import fnmatchcase
from typing import Any, Optional

from . import toml_manifests

MANIFEST_NAME = "Cargo.toml"

# What Cargo accepts in a target name, plus a length cap. Evidence strings are
# read by a guide author, so free text from the scanned repository must not
# get into them.
_TARGET_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

_WORKSPACE_MEMBER = "workspace member"
_STANDALONE = "standalone package"

# Manifest path -> parsed TOML, or None when it could not be parsed.
Manifests = dict[str, Optional[dict[str, Any]]]


def _parse(text: str) -> dict[str, Any] | None:
    # Looked up on the module at call time so there is one place that decides
    # whether a TOML parser is available.
    tomllib = toml_manifests.tomllib
    if tomllib is None:
        return None
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    return data


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _join(directory: str, relative: str) -> str:
    """Join and normalize, using ``""`` for the repository root."""
    joined = posixpath.normpath(posixpath.join(directory, relative))
    return "" if joined == "." else joined


def _is_under(path: str, directory: str) -> bool:
    return directory == "" or path == directory or path.startswith(directory + "/")


def _glob_match(path: str, pattern: str) -> bool:
    """Match a ``members`` glob, where ``*`` stays within one path segment.

    ``**`` is treated as a single segment too. That can only miss a member,
    which leaves its membership unstated, and it avoids the backtracking a
    hostile manifest could trigger with many ``**`` in one pattern.
    """
    segments, patterns = path.split("/"), pattern.split("/")
    return len(segments) == len(patterns) and all(map(fnmatchcase, segments, patterns))


def _is_excluded(package_dir: str, root_dir: str, workspace: dict[str, Any]) -> bool:
    """Cargo's rule: ``exclude`` entries are directory prefixes, not globs, and
    an explicit ``members`` entry overrides them."""
    if any(_is_under(package_dir, _join(root_dir, entry)) for entry in _strings(workspace.get("members"))):
        return False
    return any(_is_under(package_dir, _join(root_dir, entry)) for entry in _strings(workspace.get("exclude")))


def _membership(manifest_path: str, manifests: Manifests) -> str | None:
    """Say whether a package is in a workspace, or ``None`` if unsettled.

    ``None`` covers a workspace root that was not scanned or not parsed, and a
    package below a workspace root that ``members`` does not list. Cargo may
    still count the latter as a member through a path dependency.
    """
    package_dir = posixpath.dirname(manifest_path)
    data = manifests[manifest_path] or {}

    if isinstance(data.get("workspace"), dict):
        members = _strings(data["workspace"].get("members"))
        if any(_join(package_dir, member) != package_dir for member in members):
            return _WORKSPACE_MEMBER  # the root package of a real workspace
        has_nested = any(path != manifest_path and _is_under(path, package_dir) for path in manifests)
        return None if has_nested else _STANDALONE

    pointer = _table(data, "package").get("workspace")
    if isinstance(pointer, str):
        root_dir = _join(package_dir, pointer)
        root = manifests.get(posixpath.join(root_dir, MANIFEST_NAME))
        if root is None or not isinstance(root.get("workspace"), dict):
            return None
        return _listed_membership(package_dir, root_dir, root["workspace"])

    directory = package_dir
    while directory:
        directory = posixpath.dirname(directory)
        ancestor = posixpath.join(directory, MANIFEST_NAME)
        if ancestor not in manifests:
            continue
        root = manifests[ancestor]
        if root is None:
            return None
        workspace = root.get("workspace")
        if isinstance(workspace, dict) and not _is_excluded(package_dir, directory, workspace):
            return _listed_membership(package_dir, directory, workspace)
    return _STANDALONE


def _listed_membership(package_dir: str, root_dir: str, workspace: dict[str, Any]) -> str | None:
    members = _strings(workspace.get("members"))
    return _WORKSPACE_MEMBER if any(_glob_match(package_dir, _join(root_dir, member)) for member in members) else None


def _default_binaries(package_dir: str, package_name: Any, rust_files: list[str]) -> Iterator[tuple[Any, str]]:
    """Yield ``(target name, path)`` for Cargo's default binary locations:
    ``src/main.rs``, ``src/bin/<name>.rs`` and ``src/bin/<name>/main.rs``."""
    main = posixpath.join(package_dir, "src/main.rs")
    bin_dir = posixpath.join(package_dir, "src/bin") + "/"
    for path in rust_files:
        if path == main:
            yield package_name, path
        if not path.startswith(bin_dir):
            continue
        parts = path[len(bin_dir) :].split("/")
        if len(parts) == 1 and parts[0].endswith(".rs"):
            yield parts[0][: -len(".rs")], path
        elif len(parts) == 2 and parts[1] == "main.rs":
            yield parts[0], path


def _binaries(
    manifest_path: str, data: dict[str, Any], files: set[str], rust_files: list[str]
) -> Iterator[tuple[Any, str, str]]:
    """Yield ``(target name, path, how it was declared)``, ``[[bin]]`` first."""
    package_dir = posixpath.dirname(manifest_path)
    package = _table(data, "package")
    defaults = list(_default_binaries(package_dir, package.get("name"), rust_files))

    declared = data.get("bin")
    tables = [table for table in declared if isinstance(table, dict)] if isinstance(declared, list) else []
    for table in tables:
        name, path = table.get("name"), table.get("path")
        if isinstance(path, str):
            target = _join(package_dir, path)
            if target in files:
                yield name, target, "[[bin]]"
        else:
            for default_name, default_path in defaults:
                if default_name == name:
                    yield name, default_path, "[[bin]]"

    autobins = package.get("autobins")
    if not isinstance(autobins, bool):
        # A missing edition means 2015, where any [[bin]] table turns
        # auto-discovery off. `edition.workspace = true` needs a Cargo far
        # newer than that, so an inherited edition counts as a later one.
        autobins = not tables or package.get("edition", "2015") != "2015"
    if autobins:
        for name, path in defaults:
            yield name, path, "default location"


def _evidence(label: str, name: Any, details: list[str]) -> str:
    if isinstance(name, str) and _TARGET_NAME_RE.fullmatch(name):
        label = f'{label} "{name}"'
    return f"{label} ({', '.join(details)})" if details else label


def find_cargo_binaries(files: list[str], manifest_texts: dict[str, str]) -> list[dict[str, Any]]:
    """Report every scanned file that is a Cargo binary target.

    Args:
        files: The scanned file list.
        manifest_texts: Text of each scanned ``Cargo.toml``, keyed by path.

    Returns ``{"path", "kind", "evidence"}`` entries, at most one per path.
    ``kind`` is always ``"main"``: Cargo declares that a binary exists, not
    whether it is a command-line tool or a server. The evidence says how the
    target was declared and, when the manifests settle it, whether its package
    belongs to a workspace, so a reader can tell the main program from a
    detached side project. cargo-fuzz targets are labelled as such, from the
    marker cargo-fuzz itself writes to the manifest.
    """
    file_set = set(files)
    # Only these can sit in a default location; filtered once so a repository
    # with many packages does not rescan every file for each of them.
    rust_files = sorted(
        path for path in file_set if path.endswith("src/main.rs") or ("src/bin/" in path and path.endswith(".rs"))
    )
    manifests: Manifests = {path: _parse(text) for path, text in manifest_texts.items()}
    found: dict[str, dict[str, Any]] = {}

    for manifest_path in sorted(manifests):
        data = manifests[manifest_path]
        if data is None:
            for _, path in _default_binaries(posixpath.dirname(manifest_path), None, rust_files):
                evidence = "Cargo default binary location (manifest not parsed)"
                found.setdefault(path, {"path": path, "kind": "main", "evidence": evidence})
            continue
        if not isinstance(data.get("package"), dict):
            continue  # a virtual workspace manifest has no targets of its own

        is_fuzz = _table(data["package"], "metadata").get("cargo-fuzz") is True
        membership = _membership(manifest_path, manifests)
        for name, path, declared_by in _binaries(manifest_path, data, file_set, rust_files):
            if is_fuzz:
                evidence = _evidence("cargo-fuzz target", name, [])
            else:
                evidence = _evidence("Cargo binary", name, [declared_by] + ([membership] if membership else []))
            found.setdefault(path, {"path": path, "kind": "main", "evidence": evidence})

    return [found[path] for path in sorted(found)]
