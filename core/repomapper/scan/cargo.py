"""What ``Cargo.toml`` files declare: binary targets and package dependencies.

Follows Cargo's own documented rules rather than guessing from filenames, and
reads manifests with the stdlib TOML parser only. The only files opened are
scanned ``Cargo.toml`` files, so a ``path`` in a manifest can only ever match
something that was already scanned.

Where a manifest could not be parsed (malformed, or refused as hostile), its
``[[bin]]`` tables and dependencies are unreadable. Only Cargo's default binary locations are then reported, with
evidence saying the manifest was not parsed, and no dependency edge is drawn
from or to it. What is missing is stated rather than guessed.
"""

from __future__ import annotations

import posixpath
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, NamedTuple

from . import toml_manifests
from .fsutil import MAX_READ_BYTES, is_binary

MANIFEST_NAME = "Cargo.toml"

# Longest package or target name quoted in the map. Cargo has no limit, but the
# map is read by a guide author and a name is text from the scanned repository.
_MAX_NAME_LENGTH = 64

# Wildcard entries considered per workspace. Real workspaces have a handful;
# the cap keeps a hostile manifest from making every lookup slow. Going past it
# can only leave a package's membership unstated.
_MAX_MEMBER_PATTERNS = 1000

# Path segments in one members or exclude entry that is indexed. Each segment of
# a wildcard is matched on its own, so deep entries against deep packages would
# make every lookup slow. A deeper package matches no wildcard, which can only
# leave its membership unstated.
_MAX_PATTERN_SEGMENTS = 32

# Editions in which Cargo still accepts [project] for [package], and
# dev_dependencies and build_dependencies for the dashed spellings.
_PRE_2024_EDITIONS = ("2015", "2018", "2021")

_WORKSPACE_MEMBER = "workspace member"
_STANDALONE = "standalone package"

# Dependency tables and the edge kind each one declares. When one package is
# declared under several kinds, the first of them wins.
_DEPENDENCY_TABLES = (("dependencies", "normal"), ("build-dependencies", "build"), ("dev-dependencies", "dev"))
_KIND_ORDER = tuple(kind for _, kind in _DEPENDENCY_TABLES)

# Manifest path -> parsed TOML, or None when it could not be parsed.
Manifests = dict[str, dict[str, Any] | None]


def _parse(text: str) -> dict[str, Any] | None:
    data = toml_manifests.parse_toml(text)
    if data is None:
        return None
    project = data.get("project")
    if "package" not in data and isinstance(project, dict) and project.get("edition", "2015") in _PRE_2024_EDITIONS:
        data["package"] = project
    return data


def read_manifests(root: Path, files: list[str]) -> Manifests:
    """Read and parse every scanned ``Cargo.toml``, through the shared guards.

    One that is binary, unreadable, malformed or over the size limit maps to
    ``None``."""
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
                raw = handle.read(MAX_READ_BYTES + 1)
        except OSError:
            continue
        # A cut-off manifest can still parse, and would then claim that the
        # package has only the dependencies that happened to fit.
        if len(raw) <= MAX_READ_BYTES:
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


def _ancestors(directory: str) -> Iterator[str]:
    """Yield ``directory`` and every directory above it, up to the root ``""``."""
    while directory:
        yield directory
        directory = posixpath.dirname(directory)
    yield ""


def is_package_name(name: Any) -> bool:
    """Cargo's rule for package names, plus a length cap: a letter or ``_``,
    then letters, digits, ``_`` and ``-``. Python identifiers use the same
    Unicode classes, so only the dash needs handling."""
    return (
        isinstance(name, str)
        and len(name) <= _MAX_NAME_LENGTH
        and not name.startswith("-")
        and name.replace("-", "_").isidentifier()
    )


class _Workspace(NamedTuple):
    """One ``[workspace]`` table with its paths resolved, so that looking up a
    package does not walk every ``members`` entry again."""

    directory: str
    listed: frozenset[str]
    patterns: tuple[list[str], ...]
    excluded: frozenset[str]

    def excludes(self, package_dir: str) -> bool:
        """Cargo's rule: ``exclude`` entries are directory prefixes, not globs,
        and an explicit ``members`` entry overrides them."""
        above = set(_ancestors(package_dir))
        return not above.isdisjoint(self.excluded) and above.isdisjoint(self.listed)

    def lists(self, package_dir: str) -> bool:
        """Whether ``members`` names the package, where ``*`` stays within one
        path segment.

        ``**`` is treated as a single segment too. That can only miss a member,
        which leaves its membership unstated, and it avoids the backtracking a
        hostile manifest could trigger with many ``**`` in one pattern.
        """
        if package_dir in self.listed:
            return True
        if package_dir.count("/") >= _MAX_PATTERN_SEGMENTS:
            return False
        segments = package_dir.split("/")
        return any(
            len(pattern) == len(segments) and all(map(fnmatchcase, segments, pattern)) for pattern in self.patterns
        )


def _index_workspaces(manifests: Manifests) -> dict[str, _Workspace]:
    """Resolve every ``[workspace]`` table once, keyed by manifest path."""
    workspaces = {}
    for manifest_path, data in manifests.items():
        table = (data or {}).get("workspace")
        if not isinstance(table, dict):
            continue
        directory = posixpath.dirname(manifest_path)
        listed = frozenset(_join(directory, member) for member in _strings(table.get("members")))
        wildcards = sorted(member for member in listed if any(char in member for char in "*?[") and _shallow(member))
        excluded = (_join(directory, entry) for entry in _strings(table.get("exclude")))
        workspaces[manifest_path] = _Workspace(
            directory,
            listed,
            tuple(member.split("/") for member in wildcards[:_MAX_MEMBER_PATTERNS]),
            frozenset(entry for entry in excluded if _shallow(entry)),
        )
    return workspaces


def _shallow(path: str) -> bool:
    return path.count("/") < _MAX_PATTERN_SEGMENTS


def _inherits(data: dict[str, Any]) -> bool:
    """Whether a package takes anything from a workspace, which proves it is in
    one even when the root was not scanned."""
    inherited = [*_table(data, "package").values(), data.get("lints")]
    inherited.extend(spec for _, spec, _ in _declared_dependencies(data, "2015"))
    return any(isinstance(value, dict) and value.get("workspace") is True for value in inherited)


def _workspace_root(
    manifest_path: str, manifests: Manifests, workspaces: dict[str, _Workspace]
) -> tuple[str | None, bool]:
    """Find the manifest whose ``[workspace]`` governs a package, as Cargo does.

    Returns ``(root manifest path, settled)``. ``(None, True)`` means the
    package is in no workspace. ``(None, False)`` means its root was not
    scanned or not parsed, so nothing can be said.
    """
    package_dir = posixpath.dirname(manifest_path)
    for directory in _ancestors(package_dir):
        candidate = posixpath.join(directory, MANIFEST_NAME)
        if candidate not in manifests:
            continue
        data = manifests[candidate]
        if data is None:
            return None, False
        if candidate in workspaces:
            if candidate == manifest_path or not workspaces[candidate].excludes(package_dir):
                return candidate, True
            continue
        # A `package.workspace` pointer is followed wherever it is met on the
        # way up, not only in the package's own manifest.
        pointer = _table(data, "package").get("workspace")
        if isinstance(pointer, str):
            named = posixpath.join(_join(directory, pointer), MANIFEST_NAME)
            return (named, True) if named in workspaces else (None, False)
    return None, not _inherits(manifests[manifest_path] or {})


def _membership(
    manifest_path: str, manifests: Manifests, workspaces: dict[str, _Workspace], parents: set[str]
) -> str | None:
    """Say whether a package is in a workspace, or ``None`` if unsettled.

    A package below a workspace root that ``members`` does not list is
    unsettled too: Cargo may still count it as a member through a path
    dependency. ``parents`` holds every directory above a scanned manifest.
    """
    root_path, settled = _workspace_root(manifest_path, manifests, workspaces)
    if root_path is None:
        return _STANDALONE if settled else None

    package_dir, workspace = posixpath.dirname(manifest_path), workspaces[root_path]
    if root_path == manifest_path:
        if workspace.listed - {package_dir}:
            return _WORKSPACE_MEMBER  # the root package of a real workspace
        return None if package_dir in parents else _STANDALONE
    return _WORKSPACE_MEMBER if workspace.lists(package_dir) else None


def _default_binaries(files: set[str]) -> dict[str, list[tuple[str | None, str]]]:
    """Find files in Cargo's default binary locations, by package directory.

    The locations are ``src/main.rs``, ``src/bin/<name>.rs`` and
    ``src/bin/<name>/main.rs``. Each is returned as ``(target name, path)``,
    with ``None`` for ``src/main.rs``, which takes the package's name. Cargo
    skips names starting with a dot.
    """
    found: dict[str, list[tuple[str | None, str]]] = {}
    for path in sorted(files):
        if not path.endswith(".rs"):
            continue
        parts = path.split("/")
        if parts[-2:] == ["src", "main.rs"]:
            found.setdefault("/".join(parts[:-2]), []).append((None, path))
        if parts[-3:-1] == ["src", "bin"] and not parts[-1].startswith("."):
            found.setdefault("/".join(parts[:-3]), []).append((parts[-1][: -len(".rs")], path))
        if parts[-4:-2] == ["src", "bin"] and parts[-1] == "main.rs" and not parts[-2].startswith("."):
            found.setdefault("/".join(parts[:-4]), []).append((parts[-2], path))
    return found


def _binaries(
    package_dir: str, data: dict[str, Any], files: set[str], defaults: list[tuple[str | None, str]]
) -> Iterator[tuple[Any, str, str]]:
    """Yield ``(target name, path, how it was declared)``, ``[[bin]]`` first."""
    package = _table(data, "package")
    discovered = [(package.get("name") if name is None else name, path) for name, path in defaults]

    declared = data.get("bin")
    tables = [table for table in declared if isinstance(table, dict)] if isinstance(declared, list) else []
    taken_names, taken_paths = [], set()
    for table in tables:
        name, path = table.get("name"), table.get("path")
        taken_names.append(name)
        if isinstance(path, str):
            target = _join(package_dir, path)
            taken_paths.add(target)
            if target in files:
                yield name, target, "[[bin]]"
        else:
            # Cargo refuses to choose when two default locations share the name.
            matching = [default_path for default_name, default_path in discovered if default_name == name]
            if len(matching) == 1:
                yield name, matching[0], "[[bin]]"

    autobins = package.get("autobins")
    if not isinstance(autobins, bool):
        # A missing edition means 2015, where any [[bin]] table turns
        # auto-discovery off. `edition.workspace = true` needs a Cargo far
        # newer than that, so an inherited edition counts as a later one.
        autobins = not tables or package.get("edition", "2015") != "2015"
    if autobins:
        for name, path in discovered:
            # Cargo drops a discovered target if either part is already declared.
            if name not in taken_names and path not in taken_paths:
                yield name, path, "default location"


def _evidence(label: str, name: Any, details: list[str]) -> str:
    if is_package_name(name):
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
    defaults = _default_binaries(file_set)
    workspaces = _index_workspaces(manifests)
    directories = {posixpath.dirname(path) for path in manifests} - {""}
    parents = {above for directory in directories for above in _ancestors(posixpath.dirname(directory))}
    found: dict[str, dict[str, Any]] = {}

    for manifest_path in sorted(manifests):
        data = manifests[manifest_path]
        package_dir = posixpath.dirname(manifest_path)
        if data is None:
            for _, path in defaults.get(package_dir, []):
                evidence = "Cargo default binary location (manifest not parsed)"
                found.setdefault(path, {"path": path, "kind": "main", "evidence": evidence})
            continue
        if not isinstance(data.get("package"), dict):
            continue  # a virtual workspace manifest has no targets of its own

        is_fuzz = _table(data["package"], "metadata").get("cargo-fuzz") is True
        membership = _membership(manifest_path, manifests, workspaces, parents)
        for name, path, declared_by in _binaries(package_dir, data, file_set, defaults.get(package_dir, [])):
            if is_fuzz:
                evidence = _evidence("cargo-fuzz target", name, [])
            else:
                evidence = _evidence("Cargo binary", name, [declared_by] + ([membership] if membership else []))
            found.setdefault(path, {"path": path, "kind": "main", "evidence": evidence})

    return [found[path] for path in sorted(found)]


def _edition(data: dict[str, Any], root: dict[str, Any] | None) -> Any:
    """A package's edition, resolved through its workspace when inherited. A
    missing one means 2015."""
    edition = _table(data, "package").get("edition", "2015")
    if isinstance(edition, dict):
        return _table(_table(root or {}, "workspace"), "package").get("edition")
    return edition


def _declared_dependencies(data: dict[str, Any], edition: Any) -> Iterator[tuple[str, dict[str, Any], str]]:
    """Yield ``(key, specification, kind)`` from every dependency table,
    including the target-specific ones."""
    owners = [data, *(table for table in _table(data, "target").values() if isinstance(table, dict))]
    for owner in owners:
        for table_name, kind in _DEPENDENCY_TABLES:
            # Cargo reads the old spelling only when the dashed one is absent.
            if table_name not in owner and edition in _PRE_2024_EDITIONS:
                table_name = table_name.replace("-", "_")
            for key, spec in _table(owner, table_name).items():
                # A plain string is a registry version, which is never an edge.
                if isinstance(spec, dict):
                    yield key, spec, kind


def _has_local_override(data: dict[str, Any]) -> bool:
    """Whether ``[patch]`` or ``[replace]`` sends a dependency to a local path."""
    tables = [*_table(data, "patch").values(), data.get("replace")]
    return any(
        isinstance(spec, dict) and "path" in spec
        for table in tables
        if isinstance(table, dict)
        for spec in table.values()
    )


def _is_package(data: dict[str, Any] | None) -> bool:
    return is_package_name(_table(data or {}, "package").get("name"))


def find_cargo_packages(manifests: Manifests) -> tuple[list[dict[str, Any]], list[str]]:
    """Build the declared dependency graph between the scanned Cargo packages.

    Returns ``(packages, warnings)``. Each package is ``{"path", "name",
    "ecosystem", "depends_on"}``, and each ``depends_on`` entry is ``{"path",
    "kind"}`` naming another returned package by its manifest path.

    An edge needs a ``path`` dependency, declared directly or inherited from
    ``[workspace.dependencies]``, that leads to a scanned package whose name is
    the one asked for. A version-only dependency is not an edge even when the
    repository contains a package of that name, because Cargo would fetch that
    crate from the registry unless ``[patch]`` says otherwise. Anything that should have been an edge but could
    not be confirmed is left out and reported in ``warnings``.
    """
    if not manifests:
        return [], []

    packages: list[dict[str, Any]] = []
    warnings: list[str] = []
    workspaces = _index_workspaces(manifests)
    for manifest_path in sorted(manifests):
        data = manifests[manifest_path]
        if data is None:
            warnings.append(f"{manifest_path}: could not be read as TOML; left out of the Cargo package graph")
            continue
        if _has_local_override(data):
            warnings.append(
                f"{manifest_path}: [patch] or [replace] points Cargo at local packages, "
                "which is not followed; edges may be missing"
            )
        if not isinstance(data.get("package"), dict):
            continue
        if not _is_package(data):
            warnings.append(f"{manifest_path}: no valid Cargo package name; left out of the package graph")
            continue

        root_path, _ = _workspace_root(manifest_path, manifests, workspaces)
        root = manifests[root_path] if root_path else None
        shared = _table(_table(root or {}, "workspace"), "dependencies")
        kinds: dict[str, str] = {}
        for key, declared, kind in _declared_dependencies(data, _edition(data, root)):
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
            if not isinstance(spec, dict) or "path" not in spec:
                continue
            # Cargo rejects a path combined with git or with `workspace = false`,
            # and with `base` the path starts from a directory set elsewhere.
            rejected = "git" in spec or "base" in spec or ("workspace" in spec and spec["workspace"] is not True)
            if rejected or not isinstance(spec["path"], str):
                warnings.append(
                    f"{manifest_path}: a Cargo dependency is declared in a way that is not followed here; "
                    "no edge recorded"
                )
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
