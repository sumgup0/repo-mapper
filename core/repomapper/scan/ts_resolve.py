"""Resolve TypeScript and JavaScript import specifiers, with the standard library
only.

Where the specifiers come from is not this module's concern (see
``ts_accelerator.py``). It decides where one leads from three things already in
hand: the scanned file list, the parsed ``package.json`` files and the alias
tables ``tsconfig.py`` made. It opens nothing, so an import can never lead to something that was not scanned.

Requirement numbers (R11, R12, ...) refer to
https://github.com/sumgup0/repo-mapper/blob/v1.0.3/docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping
from typing import Any, NamedTuple

# TypeScript's own order: a file beats a directory's index, and .ts beats .tsx
# beats .d.ts.
_EXTENSIONS = (".ts", ".tsx", ".d.ts")

# In ES modules TypeScript imports are written with the extension of the
# compiled file, so the source is looked for first.
_SOURCE_EXTENSIONS = {
    ".js": _EXTENSIONS,
    ".jsx": (".tsx", ".ts", ".d.ts"),
    ".mjs": (".mts", ".d.mts"),
    ".cjs": (".cts", ".d.cts"),
}
_TYPESCRIPT = (".ts", ".tsx", ".mts", ".cts")  # and so every declaration file
_JAVASCRIPT = (".js", ".jsx")
_DECLARATIONS = (".d.ts", ".d.mts", ".d.cts")

# For an import in a JavaScript file: what Node adds, in its order, then what
# bundlers add too.
_SCRIPT_EXTENSIONS = (".js", ".json", ".jsx", ".ts", ".tsx")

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

# Subpaths Node accepts for its built-ins, from the same list. Any other subpath,
# such as constants/routes, is an npm package or a folder of the same name.
NODE_BUILTIN_SUBPATHS = frozenset(
    [
        "assert/strict", "dns/promises", "fs/promises", "inspector/promises", "path/posix", "path/win32",
        "readline/promises", "stream/consumers", "stream/promises", "stream/web", "timers/promises", "util/types",
    ]
)  # fmt: skip

# Prefixes of modules a JavaScript runtime provides itself, like node:.
# virtual: and astro: name modules a build tool makes up, so they stay aliases.
_RUNTIME_SCHEMES = frozenset({"bun", "cloudflare", "deno"})

# What npm accepts as a package name, with an optional scope. A bare specifier
# that does not start with one can only be an alias set up in a build tool.
_PACKAGE_NAME_RE = re.compile(r"(?:@[A-Za-z0-9-][A-Za-z0-9._-]*/)?[A-Za-z0-9-][A-Za-z0-9._-]*")

# Limits on one package.json "imports" field. Real ones stay far below them, and
# past them a hostile file could make the scan slow or hold a lot of memory. A
# field over the first two is not followed at all, and a warning says so; an
# entry over the last two is left unresolved.
_MAX_IMPORT_PATTERNS = 100
_MAX_IMPORT_KEYS = 1000
_MAX_IMPORT_BRANCHES = 20
_MAX_IMPORT_TARGET_LENGTH = 200
# Every * of a target takes the whole matched text, so a short target made of
# stars could expand to tens of kilobytes. A real one holds one star.
_MAX_EXPANDED_TARGET_LENGTH = 1000

# npm's own limit on a package name. A longer dependency name names nothing
# npm could install, and is not kept.
_MAX_PACKAGE_NAME_LENGTH = 214


class _ImportTable(NamedTuple):
    """One ``imports`` field, read once. Each entry keeps only the targets its
    conditions lead to, empty when it cannot be followed."""

    exact: dict[str, tuple[str, ...]]
    patterns: tuple[tuple[str, str, tuple[str, ...]], ...]  # (before *, after *, targets), best first


class PackageEntry(NamedTuple):
    """The files one name of a package leads to, as its ``package.json`` has them."""

    field: str  # "exports", "typings", "types", "main", "module" or "typesVersions"
    # The first is the entry. The others are the later conditions that apply too.
    # Empty when the field decides the entry but is not followed.
    targets: tuple[str, ...] = ()
    # ``exports`` gives require() another target than import.
    dual: bool = False


class PackageSummary(NamedTuple):
    """What resolution needs of one ``package.json``. A type of its own, so that
    no scanned file can pass for one (review, 2026-12-17)."""

    name: str | None
    declared: frozenset[str]
    imports: _ImportTable | None
    oversized: bool
    entry: PackageEntry | None = None  # R14: what its bare name leads to
    # R22: what "./name" leads to by ``exports``, or None when any file may be named.
    subpaths: dict[str, PackageEntry] | None = None
    # R15: what TypeScript reads for a path to its directory, never ``exports``.
    directory_entry: PackageEntry | None = None
    # What Node reads without ``exports``, and always for a path to its directory.
    # None means ``index.js``.
    script_entry: PackageEntry | None = None


class AliasTable(NamedTuple):
    """What one ``tsconfig.json`` ends up with, ``extends`` applied: its alias
    rules (R15) and where its build output comes from (R21). Built by
    ``tsconfig.py``."""

    exact: dict[str, tuple[str, ...]]
    patterns: tuple[tuple[str, str, tuple[str, ...]], ...]  # (before *, after *, targets), best first
    paths_base: str  # directory the targets are relative to
    base_url: str | None  # directory for names no rule matched
    incomplete: bool  # an extends target was not scanned, and no rules were found
    outputs: tuple[str, ...] = ()  # declarationDir and outDir, from the repository root
    source_root: str | None = None  # rootDir, from the repository root


# Directory ("" for the repository root) -> its package.json, parsed or
# summarized, or None when that file could not be read.
Packages = Mapping[str, dict[str, Any] | PackageSummary | None]


class Resolution(NamedTuple):
    """Where a specifier leads, in the terms of ``import_edges[]``."""

    to_path: str | None
    resolution: str
    confidence: str
    reason: str = ""  # "workspace" or "alias" when R19 applies


class ResolveContext(NamedTuple):
    files: frozenset[str]
    # Directory -> its PackageSummary, or None when its package.json could not
    # be read. Never the parsed file itself.
    packages: dict[str, PackageSummary | None]
    names: frozenset[str]
    declared: frozenset[str]
    # Package name -> every directory whose package.json has that name (R14).
    owners: dict[str, tuple[str, ...]]
    # Directory of a tsconfig.json -> its alias rules (R15).
    aliases: Mapping[str, AliasTable]
    # The importing files are JavaScript, so Node's rules apply (``script_context``).
    script: bool = False


_UNRESOLVED = Resolution(None, "unresolved", "high")
_UNRESOLVED_ALIAS = Resolution(None, "unresolved", "low", "alias")
_UNRESOLVED_WORKSPACE = Resolution(None, "unresolved", "low", "workspace")


def summarize_package(data: dict[str, Any] | PackageSummary | None) -> PackageSummary | None:
    """Keep only what resolution needs of one parsed ``package.json``.

    Call it as soon as each file is parsed: a hostile one can be 2 MB that
    parses into 50 MB, and identical copies cost nothing in git, so holding
    them all at once could exhaust memory (review, 2026-12-17).
    """
    if data is None or isinstance(data, PackageSummary):
        return data
    declared = [names for key in ("dependencies", "devDependencies") if isinstance(names := data.get(key), dict)]
    table = _index_imports(data.get("imports"))
    return PackageSummary(
        name=data["name"] if isinstance(data.get("name"), str) else None,
        declared=frozenset(
            name
            for names in declared
            for name in names
            if isinstance(name, str) and len(name) <= _MAX_PACKAGE_NAME_LENGTH
        ),
        imports=table,
        oversized=table is None and isinstance(data.get("imports"), dict),
        entry=_package_entry(data),
        subpaths=_package_subpaths(data),
        directory_entry=_fields_entry(data, _ENTRY_FIELDS),
        script_entry=_script_entry(data),
    )


def build_context(
    files: list[str], packages: Packages, aliases: Mapping[str, AliasTable] | None = None
) -> ResolveContext:
    """Prepare what every lookup in one scan shares. ``packages`` may hold
    parsed ``package.json`` files or the output of ``summarize_package``;
    ``aliases`` comes from ``tsconfig.load_alias_tables``."""
    tables = {directory: summarize_package(data) for directory, data in packages.items()}
    names = frozenset(table.name for table in tables.values() if table is not None and table.name)
    declared = frozenset().union(*(table.declared for table in tables.values() if table is not None))
    owners: dict[str, list[str]] = {}
    for directory, table in sorted(tables.items()):
        if table is not None and table.name:
            owners.setdefault(table.name, []).append(directory)
    return ResolveContext(
        frozenset(files), tables, names, declared, {name: tuple(dirs) for name, dirs in owners.items()}, aliases or {}
    )


def script_context(context: ResolveContext) -> ResolveContext:
    """The same repository as an import in a JavaScript file sees it. Declaration
    files are left out: nothing loads them at run time, and TypeScript's order
    would take ``index.d.ts`` over the ``index.js`` beside it."""
    files = frozenset(path for path in context.files if not path.endswith(_DECLARATIONS))
    return context._replace(files=files, script=True)


# The conditions of ``exports`` that apply to an import, whatever the settings.
_ENTRY_CONDITIONS = frozenset({"types", "import", "default"})
_ENTRY_FIELDS = ("typings", "types", "main")  # TypeScript's order


def _package_entry(data: dict[str, Any]) -> PackageEntry | None:
    """R14. What a package's bare name leads to: ``exports["."]``, or the other
    fields without ``exports``. ``exports`` without ``"."`` is ``None``: Node then
    refuses the bare name, so falling back to ``main`` would draw an import that
    cannot happen."""
    exports = data.get("exports")
    if exports is None:
        # Bundlers read ``module`` and TypeScript never does, so it comes last.
        return _fields_entry(data, (*_ENTRY_FIELDS, "module"))
    if isinstance(exports, dict) and any(isinstance(key, str) and key.startswith(".") for key in exports):
        exports = exports.get(".")
    return _exports_entry(exports)


def _fields_entry(data: dict[str, Any], fields: tuple[str, ...]) -> PackageEntry | None:
    """The first of the fields that names something. ``typesVersions`` may send
    TypeScript elsewhere, so a package that has it is not followed."""
    if "typesVersions" in data:
        return PackageEntry("typesVersions")
    for field in fields:
        target = data.get(field)
        if isinstance(target, str) and target:
            return PackageEntry(field, (target,) if len(target) <= _MAX_IMPORT_TARGET_LENGTH else ())
    return None


# What Node takes for a package without ``main``.
_NODE_DEFAULT = PackageEntry("main", ("./index.js",))


def _script_entry(data: dict[str, Any]) -> PackageEntry | None:
    """What Node reads: ``main``. A package with only ``module`` is meant for
    bundlers, which read that. ``None`` stands for ``_NODE_DEFAULT``."""
    fields = {field: data[field] for field in ("main", "module") if field in data}
    return _fields_entry(fields, ("main", "module"))


def _exports_entry(value: Any) -> PackageEntry:
    """One target of ``exports``, or the ones of its conditions in the order they
    are written, which is the order Node and TypeScript try them in."""
    targets: list[str] = []
    dual = False
    if isinstance(value, dict):
        required = value.get("require", value.get("default"))
        dual = required is not None and required != value.get("import", value.get("default"))
    for condition, target in (value if isinstance(value, dict) else {"default": value}).items():
        if condition in _ENTRY_CONDITIONS and _is_export_target(target):
            targets.append(target)
        elif condition in _ENTRY_CONDITIONS or condition == "node" or condition.startswith("types@"):
            # Where this leads is not known, or whether it applies at all. Only a
            # TypeScript file before it is certain to be taken first.
            return PackageEntry("exports", tuple(targets) if targets and targets[0].endswith(_TYPESCRIPT) else (), dual)
    return PackageEntry("exports", tuple(targets), dual)


def _is_export_target(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("./") and len(value) <= _MAX_IMPORT_TARGET_LENGTH


def _package_subpaths(data: dict[str, Any]) -> dict[str, PackageEntry] | None:
    """R22. The subpaths ``exports`` allows, each with its target; Node refuses any
    other. ``None`` without that field, when a subpath is a file of the package,
    unless ``typesVersions`` may send TypeScript elsewhere. Entries with a ``*``
    are not followed, and neither is a field over the limit or one that mixes
    subpaths with conditions, which Node and TypeScript refuse."""
    exports = data.get("exports")
    if exports is None:
        return {} if "typesVersions" in data else None
    if not isinstance(exports, dict) or len(exports) > _MAX_IMPORT_KEYS:
        return {}
    if not all(key.startswith(".") for key in exports):
        return {}
    return {key: _exports_entry(value) for key, value in exports.items() if key.startswith("./") and "*" not in key}


def _index_imports(imports: Any) -> _ImportTable | None:
    """Read an ``imports`` field once, so a lookup never walks all of it.
    ``None`` when it is missing or over the limits."""
    if not isinstance(imports, dict) or len(imports) > _MAX_IMPORT_KEYS:
        return None
    patterns = [key for key in imports if isinstance(key, str) and key.count("*") == 1]
    if len(patterns) > _MAX_IMPORT_PATTERNS:
        return None
    # Node's order: the most text before the *, then the longest key.
    patterns.sort(key=lambda key: (key.index("*"), len(key)), reverse=True)
    exact = {
        key: tuple(_import_targets(value)) for key, value in imports.items() if isinstance(key, str) and "*" not in key
    }
    ordered = []
    for key in patterns:
        before, after = key.split("*")
        ordered.append((before, after, tuple(_import_targets(imports[key]))))
    return _ImportTable(exact, tuple(ordered))


def _join(directory: str, relative: str) -> str:
    """Join and normalize, with ``""`` for the repository root. A path that
    climbs above the root keeps its leading ``..`` and so matches no file."""
    joined = posixpath.normpath(posixpath.join(directory, relative))
    return "" if joined == "." else joined


def _find_exact(path: str, context: ResolveContext) -> str | None:
    """Find the file a path names outright, preferring TypeScript sources. A path
    without an extension names no file: TypeScript only adds extensions to it.
    Node takes any path that is a file first."""
    if context.script and path in context.files:
        return path
    stem, extension = posixpath.splitext(path)
    if not extension:
        return None
    candidates = [stem + source for source in _SOURCE_EXTENSIONS.get(extension, ())]
    return next((candidate for candidate in [*candidates, path] if candidate in context.files), None)


def _added_extensions(context: ResolveContext) -> tuple[str, ...]:
    return _SCRIPT_EXTENSIONS if context.script else _EXTENSIONS


def _find_with_extension(path: str, context: ResolveContext) -> str | None:
    candidates = (path + extension for extension in _added_extensions(context))
    return next((candidate for candidate in candidates if candidate in context.files), None)


def _find_index(path: str, context: ResolveContext) -> str | None:
    candidates = [posixpath.join(path, "index" + extension) for extension in _added_extensions(context)]
    return next((candidate for candidate in candidates if candidate in context.files), None)


def _find_by_search(path: str, context: ResolveContext) -> str | None:
    """Find a file by trying extensions, then the directory's index file."""
    return _find_with_extension(path, context) or _find_index(path, context)


def _names_script(path: str, context: ResolveContext) -> bool:
    """Whether a JavaScript file has this name without its extension. It comes
    before the index file of a directory of the same name."""
    return any(path + extension in context.files for extension in _JAVASCRIPT)


def _resolve_relative(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """R11, R13. A miss is a finding about the repository, so it is confident."""
    path = _join(posixpath.dirname(from_path), specifier)
    names_directory = specifier.endswith(("/", "/.", "/..")) or specifier in (".", "..")
    if not names_directory:
        found = _find_exact(path, context) or _find_with_extension(path, context)
        if found:
            return Resolution(found, "resolved", "high")
    if path in context.packages:
        package = context.packages[path]
        if context.script and package is not None:
            return _find_entry(path, package.script_entry or _NODE_DEFAULT, context)
        # TypeScript reads that package.json (types, main) before any index file.
        # Following it is phase B, so this is a package of the repository.
        return _UNRESOLVED_WORKSPACE
    if not names_directory and _names_script(path, context):
        # Node and TypeScript take the script before the directory, but with the
        # node10 setting TypeScript takes the index, so neither is drawn.
        return _UNRESOLVED
    found = _find_index(path, context)
    return Resolution(found, "resolved", "high") if found else _UNRESOLVED


def _resolve_bare(specifier: str, context: ResolveContext, *, follow_workspace: bool = True) -> Resolution:
    """R12, R14, R19, R22. Say what kind of thing a package specifier names. Only
    one that names a workspace package is followed to a file, and not when
    ``follow_workspace`` is off."""
    scheme, colon, rest = specifier.partition(":")
    if colon and scheme in _RUNTIME_SCHEMES:
        return Resolution(None, "external", "high")
    if colon and scheme == "npm":
        # npm:name@version names a registry package, judged like a bare one. A
        # scoped name starts with @, so the version is after the second @.
        scope = "@" if rest.startswith("@") else ""
        name = scope + rest[len(scope) :].split("@")[0]
        # The registry package may differ from the workspace copy of that name.
        return _resolve_bare(name, context, follow_workspace=False) if name.strip("@") else _UNRESOLVED
    if colon and scheme == "jsr":
        return _UNRESOLVED  # a registry package.json cannot declare
    package = "/".join(specifier.split("/", 2)[: 2 if specifier.startswith("@") else 1])
    if specifier.startswith("node:") or specifier in NODE_BUILTINS or specifier in NODE_BUILTIN_SUBPATHS:
        return Resolution(None, "external", "high")
    # Before the dependency check: a workspace package is usually declared as a
    # dependency too, but it is this repository's own code.
    if package in context.names:
        if not follow_workspace:
            return _UNRESOLVED_WORKSPACE
        subpath = specifier[len(package) + 1 :] if specifier != package else None
        return _resolve_workspace(package, subpath, context)
    if not _PACKAGE_NAME_RE.fullmatch(package):
        return _UNRESOLVED_ALIAS
    return Resolution(None, "third_party", "high") if package in context.declared else _UNRESOLVED


# What TypeScript compiles into a file with each extension, longest first.
_BUILT_FROM = {
    ".d.mts": (".mts",),
    ".d.cts": (".cts",),
    ".d.ts": (".ts", ".tsx"),
    ".mjs": (".mts",),
    ".cjs": (".cts",),
    ".js": (".ts", ".tsx"),
}


def _find_source(owner: str, path: str, context: ResolveContext) -> str | None:
    """R21. The one source a build output comes from, by the ``tsconfig.json`` of
    the package itself. Without both directories nothing says where it is."""
    table = context.aliases.get(owner)
    built = next((extension for extension in _BUILT_FROM if path.endswith(extension)), None)
    if table is None or table.source_root is None or built is None:
        return None
    inside = [output + "/" if output else "" for output in table.outputs]
    inside = [output for output in inside if path.startswith(output)]
    if built.startswith(".d."):
        # declarationDir is often a directory inside outDir, and a declaration
        # there mirrors the sources from that directory on.
        inside = sorted(inside, key=len)[-1:]
    found: set[str] = set()
    for output in inside:
        stem = _join(table.source_root, path[len(output) : -len(built)])
        found.update(stem + extension for extension in _BUILT_FROM[built] if stem + extension in context.files)
    return found.pop() if len(found) == 1 else None


def _find_package_file(owner: str, relative: str, context: ResolveContext) -> Resolution:
    """Find a file that a workspace package names as it is written, or the source of
    one that is build output. Anything less certain stays ``unresolved``/``low``
    with the ``workspace`` reason, so the run-level warning still counts it."""
    if not _stays_in_package(relative):
        return _UNRESOLVED_WORKSPACE
    path = _join(owner, relative)
    found = _find_exact(path, context)
    if found:
        return Resolution(found, "resolved", "high")
    found = _find_source(owner, path, context)
    return Resolution(found, "resolved", "low") if found else _UNRESOLVED_WORKSPACE


def _stays_in_package(relative: str) -> bool:
    """The same segments R18 refuses, which also keeps the path in the package."""
    return {"", ".", "..", "node_modules"}.isdisjoint(relative.split("/"))


def _resolve_workspace(name: str, subpath: str | None, context: ResolveContext) -> Resolution:
    """Follow the name of a workspace package to its entry (R14), or a path below
    the name to a file of the package (R22)."""
    owners = context.owners.get(name, ())
    package = context.packages.get(owners[0]) if len(owners) == 1 else None
    if package is None:
        return _UNRESOLVED_WORKSPACE  # two packages share the name, so which one is meant is unknown
    owner = owners[0]
    if subpath is None:
        by_exports = package.entry is not None and package.entry.field == "exports"
        entry = (package.script_entry or _NODE_DEFAULT) if context.script and not by_exports else package.entry
        return _find_entry(owner, entry, context)
    if package.subpaths is not None:
        return _find_entry(owner, package.subpaths.get("./" + subpath), context)
    result = _find_package_file(owner, subpath, context)
    if result.to_path is not None or not _stays_in_package(subpath):
        return result
    # Node loads x.js for a subpath x where TypeScript reads x/index.ts, so with
    # both there nothing is drawn.
    found, followed = _find_target(owner, subpath, "", context)
    return Resolution(found, "resolved", "low") if found and followed else _UNRESOLVED_WORKSPACE


def _find_entry(owner: str, entry: PackageEntry | None, context: ResolveContext) -> Resolution:
    """Find the file an entry names. Node and TypeScript take a target of
    ``exports`` as it is written, and TypeScript searches from the other fields."""
    if entry is None:
        return _UNRESOLVED_WORKSPACE
    targets = entry.targets
    if context.script:
        # Node skips ``types``. Whether import or require() was written is not
        # recorded, so a package that tells them apart is not followed.
        targets = () if entry.dual else tuple(path for path in targets if not path.endswith(_DECLARATIONS))
    if not targets:
        return _UNRESOLVED_WORKSPACE
    target = targets[0]
    if target.startswith(("/", "../")) or (target.startswith(".") and not target.startswith("./")):
        return _UNRESOLVED_WORKSPACE
    relative = target.removeprefix("./")
    result = _find_package_file(owner, relative, context)
    if result.to_path is None and entry.field != "exports" and _stays_in_package(relative):
        found = _find_by_search(_join(owner, relative), context)
        result = Resolution(found, "resolved", "low") if found else result
    if result.to_path is None or _comes_second(owner, entry, result.to_path, context):
        return _UNRESOLVED_WORKSPACE
    return result._replace(confidence="low") if entry.field == "module" else result


def _comes_second(owner: str, entry: PackageEntry, found: str, context: ResolveContext) -> bool:
    """Whether TypeScript would take another file than the one the entry names. It
    looks for a TypeScript file everywhere, down to the index of the package,
    before it takes any other, and it never reads ``module``."""
    if entry.field == "module":
        return _find_package_index(owner, context) not in (None, found)
    if context.script:
        return False  # Node takes the file the entry names
    if found.endswith(_TYPESCRIPT):
        return False
    if entry.field == "exports":
        later = [_find_exact(_join(owner, target), context) for target in entry.targets[1:]]
        return any(path is not None and path.endswith(_TYPESCRIPT) for path in later)
    # typings and types can only name a TypeScript file.
    return entry.field != "main" or _find_index(owner, context) is not None


def _find_package_index(owner: str, context: ResolveContext) -> str | None:
    """The index file TypeScript takes for a package whose fields name nothing."""
    scripts = [_join(owner, "index" + extension) for extension in _JAVASCRIPT]
    return _find_index(owner, context) or next((path for path in scripts if path in context.files), None)


def _match_import_entry(specifier: str, table: _ImportTable) -> list[str]:
    """The targets Node would use, with the matched text in place of each ``*``.
    An exact key wins, and only a pattern substitutes. Empty when a target would
    expand past ``_MAX_EXPANDED_TARGET_LENGTH``; its length is computed first."""
    if specifier in table.exact:
        return list(table.exact[specifier])
    for before, after, targets in table.patterns:
        if len(specifier) > len(before) + len(after) and specifier.startswith(before) and specifier.endswith(after):
            matched = specifier[len(before) : len(specifier) - len(after)]
            longest = max((len(target) + target.count("*") * (len(matched) - 1) for target in targets), default=0)
            if longest > _MAX_EXPANDED_TARGET_LENGTH:
                return []
            return [target.replace("*", matched) for target in targets]
    return []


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
        if isinstance(value, dict) and value and len(value) <= _MAX_IMPORT_BRANCHES:
            pending.extend(value.values())
        elif isinstance(value, str) and len(value) <= _MAX_IMPORT_TARGET_LENGTH:
            targets.append(value)
        else:
            return []
    return targets


def _resolve_import_target(target: str, package_dir: str, context: ResolveContext) -> Resolution:
    if target.startswith("#"):
        return _UNRESOLVED  # Node does not follow one entry to another
    if target.startswith(".") and not target.startswith("./"):
        return _UNRESOLVED  # Node requires a local target to start with ./
    if not target.startswith("./"):
        return _resolve_bare(target, context)
    # Node refuses these segments, which also keeps the path in the package.
    if not {"", ".", "..", "node_modules"}.isdisjoint(target[2:].split("/")):
        return _UNRESOLVED
    path = _join(package_dir, target)
    found = _find_exact(path, context)
    if found:
        return Resolution(found, "resolved", "high")
    # Node would stop here. Bundlers go on to search, so the target is likely
    # but not certain. They take a script before the directory, and it is not
    # followed here.
    found = _find_with_extension(path, context)
    if found is None and not _names_script(path, context):
        found = _find_index(path, context)
    return Resolution(found, "resolved", "low") if found else _UNRESOLVED


def _resolve_package_import(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """R18. Resolve ``#name`` through the nearest ``package.json``, as Node does."""
    directory = posixpath.dirname(from_path)
    while directory and directory not in context.packages:
        directory = posixpath.dirname(directory)
    package = context.packages.get(directory)
    if directory in context.packages and (package is None or package.oversized):
        # The manifest was not read, so whether it defines this name is unknown.
        return Resolution(None, "unresolved", "low")
    table = package.imports if package is not None else None
    if table is None:
        return _UNRESOLVED
    targets = _match_import_entry(specifier, table)
    results = {_resolve_import_target(target, directory, context) for target in targets}
    if len(results) == 1:
        return results.pop()
    paths = {result.to_path for result in results}
    if len(paths) == 1 and None not in paths:
        return Resolution(paths.pop(), "resolved", "low")  # same file, not equally sure
    if any(_names_workspace_package(target, context) for target in targets):
        return _UNRESOLVED_WORKSPACE  # a limit of this scan, not a finding about the repository
    return _UNRESOLVED


def _names_workspace_package(target: str, context: ResolveContext) -> bool:
    if target.startswith((".", "#")):
        return False
    return _resolve_bare(target, context, follow_workspace=False).reason == "workspace"


def governing_config(from_path: str, context: ResolveContext) -> str | None:
    """The directory of the nearest ``tsconfig.json`` above a file, or ``None``."""
    directory = posixpath.dirname(from_path)
    while directory and directory not in context.aliases:
        directory = posixpath.dirname(directory)
    return directory if directory in context.aliases else None


class _AliasRule(NamedTuple):
    """The one rule TypeScript would use for a name."""

    particular: bool  # it names something, which a catch-all ``*`` does not
    targets: list[str]  # with the matched text in place of the first ``*``
    written: tuple[str, ...]  # the same as the config has them


def _match_alias(specifier: str, table: AliasTable) -> _AliasRule | None:
    if specifier in table.exact:
        return _AliasRule(True, list(table.exact[specifier]), table.exact[specifier])
    for before, after, targets in table.patterns:
        if len(specifier) >= len(before) + len(after) and specifier.startswith(before) and specifier.endswith(after):
            # When nothing was matched TypeScript leaves the * as it is, which
            # names no file.
            matched = specifier[len(before) : len(specifier) - len(after)] or "*"
            return _AliasRule(bool(before), [target.replace("*", matched, 1) for target in targets], targets)
    return None


def _find_target(base: str, target: str, written: str, context: ResolveContext) -> tuple[str | None, bool]:
    """Find the file a target leads to in TypeScript's order, and whether this
    version follows it. It does not when that is a JavaScript file named without
    its extension, or a file named with another one, but such a file still hides
    whatever comes after it.

    A target ending in a slash names a directory. One with its own
    ``package.json`` is left to ``_resolve_bare``, since TypeScript reads that
    file before any index."""
    path = _join(base, target)
    if not target.endswith("/"):
        if posixpath.splitext(written)[1] in _SOURCE_EXTENSIONS and path in context.files:
            return path, True
        found = _find_exact(path, context) or _find_with_extension(path, context)
        if found:
            return found, True
        hiding = [path + extension for extension in _JAVASCRIPT]
        stem, extension = posixpath.splitext(path)
        if extension in (".ts", ".tsx"):
            # TypeScript reads the name of a missing x.ts as x with any extension.
            hiding.extend(stem + other for other in (*_EXTENSIONS, *_JAVASCRIPT))
        hidden_by = next((candidate for candidate in hiding if candidate in context.files), None)
        if hidden_by:
            return hidden_by, False
    if path in context.packages:
        return None, False
    found = _find_index(path, context)
    if found:
        return found, True
    scripts = [posixpath.join(path, "index" + extension) for extension in _JAVASCRIPT]
    return next((script for script in scripts if script in context.files), None), False


def _find_by_directory(directory: str, entry: PackageEntry | None, context: ResolveContext) -> str | None:
    """The file TypeScript takes for a path to a package's directory."""
    if entry is None:
        return _find_package_index(directory, context)
    if not entry.targets:
        return None
    found, _ = _find_target(directory, entry.targets[0], "", context)
    return found or _find_entry(directory, entry, context).to_path  # build output has a source (R21)


def _resolve_alias(from_path: str, specifier: str, otherwise: Resolution, context: ResolveContext) -> Resolution:
    """R15. Follow the alias rule of the nearest ``tsconfig.json`` that matches, or
    its ``baseUrl`` when none does. ``otherwise`` is what the specifier is without
    them. It stays the answer when they lead nowhere, except that a rule made for
    the name shows it to be an alias and not an unexplained import, and when it is
    the first file they reach, since ``package.json`` proves that edge by itself
    (R14, R22)."""
    directory = governing_config(from_path, context)
    if directory is None:
        return otherwise
    table = context.aliases[directory]
    rule = _match_alias(specifier, table)
    if rule is not None:
        base, targets = table.paths_base, list(zip(rule.targets, rule.written, strict=True))
    elif table.base_url is not None:
        base, targets = table.base_url, [(specifier, "")]
    else:
        return otherwise
    found: list[str] = []
    hidden = False  # by a file that comes first and is not followed
    for target, written in targets:
        path, followed = _find_target(base, target, written, context)
        if path is None and (directory := _join(base, target)) in context.packages:
            # TypeScript reads that package.json, but not its exports. Only the
            # package's own name has been followed here, so the two must agree.
            package = context.packages[directory]
            if package is not None and package.name == specifier:
                path = _find_by_directory(directory, package.directory_entry, context)
                if path is None and package.directory_entry is None:
                    continue  # nothing there, so TypeScript goes on
                path = path if path == otherwise.to_path else None
            followed = path is not None
            path = path or directory
        if path is not None and followed:
            found.append(path)
        elif path is not None and not found:
            hidden = True
    if found and not hidden and otherwise.to_path == found[0]:
        return otherwise
    if len(set(found)) > 1 or (hidden and (found or otherwise.to_path is not None)):
        # TypeScript takes the first, but an earlier target may be generated code
        # that was not scanned, so which file is meant is not known.
        return _UNRESOLVED_ALIAS
    if found:
        return Resolution(found[0], "resolved", "low")
    particular = rule is not None and rule.particular
    return _UNRESOLVED_ALIAS if particular and otherwise == _UNRESOLVED else otherwise


def resolve_specifier(from_path: str, specifier: str, context: ResolveContext) -> Resolution:
    """Resolve one specifier, exactly as written in ``from_path``."""
    if specifier in (".", "..") or specifier.startswith(("./", "../")):
        return _resolve_relative(from_path, specifier, context)
    if specifier.startswith("#"):
        result = _resolve_package_import(from_path, specifier, context)
        if result.resolution != "unresolved":
            return result  # Node reads that field at run time, and never a tsconfig
    else:
        result = _resolve_bare(specifier, context)
        # The runtime provides these itself, whatever the config says.
        if result.resolution == "external" or ":" in specifier:
            return result
    return _resolve_alias(from_path, specifier, result, context)
