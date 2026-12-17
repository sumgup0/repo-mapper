"""What ``Cargo.toml`` files declare: binary targets and package dependencies.

Follows Cargo's own documented rules rather than guessing from filenames, and
reads manifests with the stdlib TOML parser only. The only files opened are
scanned ``Cargo.toml`` files, so a ``path`` in a manifest can only ever match
something that was already scanned.

Where a manifest could not be parsed (``tomllib`` is missing below Python 3.11,
or the file is malformed), its ``[[bin]]`` tables and dependencies are
unreadable. Only Cargo's default binary locations are then reported, with
evidence saying the manifest was not parsed, and no dependency edge is drawn
from or to it. What is missing is stated rather than guessed.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Optional

from . import toml_manifests
from .fsutil import MAX_READ_BYTES, is_binary

MANIFEST_NAME = "Cargo.toml"

# What Cargo accepts in a package or target name, plus a length cap. The map is
# read by a guide author, so free text from the scanned repository must not
# get into it through a name.
_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

_WORKSPACE_MEMBER = "workspace member"
_STANDALONE = "standalone package"

# Dependency tables and the edge kind each one declares. Cargo also accepted the
# underscore spellings before the 2024 edition.
_DEPENDENCY_TABLES = (
    ("dependencies", "normal"),
    ("build-dependencies", "build"),
    ("build_dependencies", "build"),
    ("dev-dependencies", "dev"),
    ("dev_dependencies", "dev"),
)
# When one package is declared under several kinds, the first of these wins.
_KIND_ORDER = ("normal", "build", "dev")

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


def read_manifests(root: Path, files: list[str]) -> Manifests:
    """Read and parse every scanned ``Cargo.toml``, through the shared guards."""
    manifests: Manifests = {}
    for relpath in files:
        if posixpath.basename(relpath) != MANIFEST_NAME:
            continue
        manifests[relpath] = None
        path = root / relpath
        if is_binary(path):
            continue
        try:
            with open(path, "rb") as handle:
                raw = handle.read(MAX_READ_BYTES)
        except OSError:
            continue
        manifests[relpath] = _parse(raw.decode("utf-8", "replace"))
    return manifests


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


def _workspace_root(manifest_path: str, manifests: Manifests) -> tuple[str | None, bool]:
    """Find the manifest whose ``[workspace]`` governs a package, as Cargo does.

    Returns ``(root manifest path, settled)``. ``(None, True)`` means the
    package is in no workspace. ``(None, False)`` means its root was not
    scanned or not parsed, so nothing can be said.
    """
    package_dir = posixpath.dirname(manifest_path)
    data = manifests[manifest_path] or {}
    if isinstance(data.get("workspace"), dict):
        return manifest_path, True

    pointer = _table(data, "package").get("workspace")
    if isinstance(pointer, str):
        named = posixpath.join(_join(package_dir, pointer), MANIFEST_NAME)
        root = manifests.get(named)
        is_root = root is not None and isinstance(root.get("workspace"), dict)
        return (named, True) if is_root else (None, False)

    directory = package_dir
    while directory:
        directory = posixpath.dirname(directory)
        ancestor = posixpath.join(directory, MANIFEST_NAME)
        if ancestor not in manifests:
            continue
        root = manifests[ancestor]
        if root is None:
            return None, False
        workspace = root.get("workspace")
        if isinstance(workspace, dict) and not _is_excluded(package_dir, directory, workspace):
            return ancestor, True
    return None, True


def _membership(manifest_path: str, manifests: Manifests) -> str | None:
    """Say whether a package is in a workspace, or ``None`` if unsettled.

    A package below a workspace root that ``members`` does not list is
    unsettled too: Cargo may still count it as a member through a path
    dependency.
    """
    root_path, settled = _workspace_root(manifest_path, manifests)
    if root_path is None:
        return _STANDALONE if settled else None

    package_dir, root_dir = posixpath.dirname(manifest_path), posixpath.dirname(root_path)
    members = [
        _join(root_dir, member) for member in _strings(_table(manifests[root_path] or {}, "workspace").get("members"))
    ]
    if root_path == manifest_path:
        if any(member != package_dir for member in members):
            return _WORKSPACE_MEMBER  # the root package of a real workspace
        has_nested = any(path != manifest_path and _is_under(path, package_dir) for path in manifests)
        return None if has_nested else _STANDALONE
    return _WORKSPACE_MEMBER if any(_glob_match(package_dir, member) for member in members) else None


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
    if isinstance(name, str) and _NAME_RE.fullmatch(name):
        label = f'{label} "{name}"'
    return f"{label} ({', '.join(details)})" if details else label


def find_cargo_binaries(files: list[str], manifests: Manifests) -> list[dict[str, Any]]:
    """Report every scanned file that is a Cargo binary target.

    Args:
        files: The scanned file list.
        manifests: Every scanned ``Cargo.toml``, from ``read_manifests``.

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


def _declared_dependencies(data: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any], str]]:
    """Yield ``(key, specification, kind)`` from every dependency table,
    including the target-specific ones."""
    owners = [data, *(table for table in _table(data, "target").values() if isinstance(table, dict))]
    for owner in owners:
        for table_name, kind in _DEPENDENCY_TABLES:
            for key, spec in _table(owner, table_name).items():
                # A plain string is a registry version, which is never an edge.
                if isinstance(spec, dict):
                    yield key, spec, kind


def _is_package(data: dict[str, Any] | None) -> bool:
    name = _table(data or {}, "package").get("name")
    return isinstance(name, str) and _NAME_RE.fullmatch(name) is not None


def find_cargo_packages(manifests: Manifests) -> tuple[list[dict[str, Any]], list[str]]:
    """Build the declared dependency graph between the scanned Cargo packages.

    Returns ``(packages, warnings)``. Each package is ``{"path", "name",
    "ecosystem", "depends_on"}``, and each ``depends_on`` entry is ``{"path",
    "kind"}`` naming another returned package by its manifest path.

    An edge needs a ``path`` dependency, declared directly or inherited from
    ``[workspace.dependencies]``, that leads to a scanned package whose name is
    the one asked for. A version-only dependency is not an edge even when the
    repository contains a package of that name, because Cargo would fetch that
    crate from the registry. Anything that should have been an edge but could
    not be confirmed is left out and reported in ``warnings``.
    """
    if not manifests:
        return [], []
    if toml_manifests.tomllib is None:
        return [], ["Cargo package graph not extracted: reading Cargo.toml requires Python 3.11+"]

    packages: list[dict[str, Any]] = []
    warnings: list[str] = []
    for manifest_path in sorted(manifests):
        data = manifests[manifest_path]
        if data is None or not isinstance(data.get("package"), dict):
            continue
        if not _is_package(data):
            warnings.append(f"{manifest_path}: no valid Cargo package name; left out of the package graph")
            continue

        root_path, _ = _workspace_root(manifest_path, manifests)
        shared = _table(_table(manifests[root_path] or {}, "workspace"), "dependencies") if root_path else {}
        kinds: dict[str, str] = {}
        for key, declared, kind in _declared_dependencies(data):
            spec: Any = declared
            base = posixpath.dirname(manifest_path)
            if declared.get("workspace") is True:
                if root_path is None or key not in shared:
                    warnings.append(
                        f"{manifest_path}: inherits Cargo dependencies that its workspace manifest "
                        "does not settle; edges may be missing"
                    )
                    continue
                spec, base = shared[key], posixpath.dirname(root_path)
            if not isinstance(spec, dict) or not isinstance(spec.get("path"), str):
                continue

            target = posixpath.join(_join(base, spec["path"]), MANIFEST_NAME)
            target_data = manifests.get(target)
            wanted = spec.get("package", key)
            if not _is_package(target_data) or _table(target_data or {}, "package")["name"] != wanted:
                warnings.append(
                    f"{manifest_path}: a Cargo path dependency does not lead to a scanned package "
                    "of that name; no edge recorded"
                )
            elif target != manifest_path:  # a package may list itself to enable features in tests
                kinds[target] = min(kind, kinds.get(target, kind), key=_KIND_ORDER.index)

        packages.append(
            {
                "path": manifest_path,
                "name": data["package"]["name"],
                "ecosystem": "cargo",
                "depends_on": [{"path": target, "kind": kinds[target]} for target in sorted(kinds)],
            }
        )
    return packages, warnings
