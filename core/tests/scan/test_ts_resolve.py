"""Where a TypeScript import specifier leads, decided from the scanned file list
and parsed ``package.json`` files alone."""

from __future__ import annotations

import pytest
from repomapper.scan.ts_resolve import (
    AliasTable,
    PackageSummary,
    build_context,
    governing_config,
    resolve_specifier,
    script_context,
    summarize_package,
)


def _resolve(specifier, files, *, from_path="src/a.ts", packages=None):
    context = build_context([from_path, *files], packages or {})
    result = resolve_specifier(from_path, specifier, context)
    return result.to_path, result.resolution, result.confidence


@pytest.mark.parametrize(
    ("specifier", "files", "expected"),
    [
        ("./b", ["src/b.ts", "src/b.tsx", "src/b/index.ts"], "src/b.ts"),
        ("./b", ["src/b.tsx", "src/b.d.ts"], "src/b.tsx"),
        ("./b", ["src/b.d.ts", "src/b/index.ts"], "src/b.d.ts"),
        ("./b", ["src/b/index.tsx"], "src/b/index.tsx"),
        ("./b/", ["src/b.ts", "src/b/index.ts"], "src/b/index.ts"),
        ("./lib/b.js", ["src/lib/b.ts", "src/lib/b.js"], "src/lib/b.ts"),
        ("./b.js", ["src/b.tsx"], "src/b.tsx"),
        ("./b.js", ["src/b.js"], "src/b.js"),
        ("./b.jsx", ["src/b.tsx", "src/b.jsx"], "src/b.tsx"),
        ("./b.mjs", ["src/b.mts"], "src/b.mts"),
        ("./b.cjs", ["src/b.cts"], "src/b.cts"),
        ("./b.test", ["src/b.test.ts"], "src/b.test.ts"),
        ("./data.json", ["src/data.json"], "src/data.json"),
        ("../c", ["c.ts"], "c.ts"),
        (".", ["src/index.ts"], "src/index.ts"),
        ("./", ["src/index.ts"], "src/index.ts"),
        ("..", ["index.ts"], "index.ts"),
    ],
)
def test_relative_specifier_resolves_in_typescript_order(specifier, files, expected):
    assert _resolve(specifier, files) == (expected, "resolved", "high")


@pytest.mark.parametrize(
    ("specifier", "files"),
    [
        ("./missing", []),
        ("./B", ["src/b.ts"]),
        ("../../../etc/passwd", ["etc/passwd"]),
        ("../../a", ["a.ts"]),
        ("./icon.svg?raw", ["src/icon.svg"]),
        (".hidden", ["src/hidden.ts", ".hidden.ts"]),
    ],
    ids=["missing", "other case", "far outside", "just outside", "bundler suffix", "not relative"],
)
def test_specifier_that_names_no_scanned_file_is_unresolved(specifier, files):
    to_path, resolution, _confidence = _resolve(specifier, files)
    assert (to_path, resolution) == (None, "unresolved")


def test_missing_relative_file_is_a_confident_finding():
    assert _resolve("./missing", []) == (None, "unresolved", "high")


@pytest.mark.parametrize("index", ["src/b/index.ts", "src/b/index.tsx", "src/b/index.d.ts"])
@pytest.mark.parametrize("script", ["src/b.js", "src/b.jsx"])
def test_javascript_file_hides_the_index_from_a_relative_import(script, index):
    """TypeScript 6.0.3 takes the script, or the index with the older node10
    setting, so neither is drawn. A trailing slash can only mean the directory."""
    assert _resolve("./b", [script, index]) == (None, "unresolved", "high")
    assert _resolve("./b/", [script, index]) == (index, "resolved", "high")


# --- Bare specifiers ----------------------------------------------------------

_WORKSPACE = {
    "": {"name": "acme", "devDependencies": {"zod": "^4"}},
    "packages/api": {"name": "@acme/api", "dependencies": {"@acme/core": "workspace:*", "@types/node": "1"}},
    "packages/core": {"name": "@acme/core"},
    "broken": None,
    "odd": {"name": 3, "dependencies": ["zap"], "devDependencies": None},
}


def _bare(specifier):
    context = build_context(["packages/api/src/a.ts"], _WORKSPACE)
    return resolve_specifier("packages/api/src/a.ts", specifier, context)


@pytest.mark.parametrize("specifier", ["node:fs", "node:test", "fs", "fs/promises", "path"])
def test_node_builtin_is_external(specifier):
    assert _bare(specifier) == (None, "external", "high", "")


@pytest.mark.parametrize("specifier", ["zod", "zod/v4", "@types/node", "@types/node/fs"])
def test_declared_dependency_is_third_party(specifier):
    assert _bare(specifier) == (None, "third_party", "high", "")


@pytest.mark.parametrize("specifier", ["left-pad", "@other/pkg", "zodiac", "zap"])
def test_undeclared_package_is_unresolved(specifier):
    assert _bare(specifier) == (None, "unresolved", "high", "")


@pytest.mark.parametrize("specifier", ["@acme/core", "@acme/core/x"])
def test_package_of_this_repository_is_not_called_third_party(specifier):
    """It is declared as a dependency, but it is this repository's own code."""
    assert _bare(specifier) == (None, "unresolved", "low", "workspace")


@pytest.mark.parametrize("specifier", ["@/lib/x", "~/x", "$app/x", "virtual:x", "/x", "@acme", "_x", ""])
def test_specifier_that_cannot_be_a_package_is_an_alias(specifier):
    assert _bare(specifier) == (None, "unresolved", "low", "alias")


# --- The package.json "imports" field -------------------------------------------


def _imports(specifier, imports, files, **packages):
    """Import from ``ui/src/a.ts``, governed by ``ui/package.json``."""
    manifests = {"": {"devDependencies": {"zod": "1"}}, "ui": {"imports": imports}, **packages}
    return _resolve(specifier, files, from_path="ui/src/a.ts", packages=manifests)


_LIB = {"#lib/*": "./src/lib/*"}
_UNRESOLVED = (None, "unresolved", "high")


@pytest.mark.parametrize(
    ("imports", "specifier", "files", "expected"),
    [
        (_LIB, "#lib/b.js", ["ui/src/lib/b.ts"], "ui/src/lib/b.ts"),
        (_LIB, "#lib/x/y.ts", ["ui/src/lib/x/y.ts"], "ui/src/lib/x/y.ts"),
        (_LIB, "#lib/c.css", ["ui/src/lib/c.css"], "ui/src/lib/c.css"),
        ({"#a/*": "./one/*", "#a/b/*": "./two/*"}, "#a/b/c.ts", ["ui/one/b/c.ts", "ui/two/c.ts"], "ui/two/c.ts"),
        ({"#a/b": "./x.ts", "#a/*": "./y/*"}, "#a/b", ["ui/x.ts", "ui/y/b"], "ui/x.ts"),
        ({"#f/*.js": "./f/*.ts", "#f/*": "./g/*"}, "#f/x.js", ["ui/f/x.ts", "ui/g/x.js"], "ui/f/x.ts"),
        ({"#t/*": "./t/*/*.ts"}, "#t/x", ["ui/t/x/x.ts"], "ui/t/x/x.ts"),
        ({"#d": {"node": "./d.ts", "default": {"import": "./d.ts"}}}, "#d", ["ui/d.ts"], "ui/d.ts"),
    ],
    ids=["js to ts", "nested", "asset", "longest prefix", "exact first", "suffix", "star twice", "conditions agree"],
)
def test_imports_field_names_a_file(imports, specifier, files, expected):
    assert _imports(specifier, imports, files) == (expected, "resolved", "high")


@pytest.mark.parametrize("found", ["ui/src/lib/c.ts", "ui/src/lib/c/index.ts"])
def test_imports_target_found_only_by_searching_is_low_confidence(found):
    """Node does not add extensions here. Only a bundler would find this file."""
    assert _imports("#lib/c", _LIB, [found]) == (found, "resolved", "low")


@pytest.mark.parametrize("index", ["ui/src/lib/c/index.ts", "ui/src/lib/c/index.tsx", "ui/src/lib/c/index.d.ts"])
@pytest.mark.parametrize("script", ["ui/src/lib/c.js", "ui/src/lib/c.jsx"])
def test_javascript_file_hides_the_index_from_an_imports_target(script, index):
    """A bundler that searches takes the script. TypeScript and Node find nothing."""
    assert _imports("#lib/c", _LIB, [script, index]) == _UNRESOLVED


def test_imports_target_can_be_an_external_package():
    assert _imports("#z", {"#z": "zod"}, []) == (None, "third_party", "high")
    assert _imports("#fs", {"#fs": "node:fs"}, []) == (None, "external", "high")


@pytest.mark.parametrize(
    ("imports", "specifier", "files"),
    [
        (_LIB, "#lib/gone.ts", []),
        (_LIB, "#lib/", ["ui/src/lib/index.ts"]),
        (_LIB, "#other/x.ts", ["ui/src/lib/x.ts"]),
        ({"#d": {"node": "./n.ts", "default": "./d.ts"}}, "#d", ["ui/n.ts", "ui/d.ts"]),
        ({"#d": {"node": None, "default": "./d.ts"}}, "#d", ["ui/d.ts"]),
        ({"#p/*": None}, "#p/x.ts", ["ui/x.ts"]),
        ({"#p/*": ["./a/*"]}, "#p/x.ts", ["ui/a/x.ts"]),
        ({"#p/*": 3}, "#p/x.ts", []),
        ({"#p": {}}, "#p", []),
        ({"#up/*": "./../other/*"}, "#up/x.ts", ["other/x.ts"]),
        (_LIB, "#lib/../../../other/x.ts", ["other/x.ts"]),
        ({"#m/*": "./node_modules/*"}, "#m/x.ts", ["ui/node_modules/x.ts"]),
        ({"#a": "#a"}, "#a", []),
        ({"#two*/*": "./x/*"}, "#two*/x.ts", ["ui/x/x.ts"]),
        (["#p"], "#p", []),
    ],
)
def test_imports_entry_that_settles_nothing_is_unresolved(imports, specifier, files):
    assert _imports(specifier, imports, files) == _UNRESOLVED


@pytest.mark.parametrize(
    ("nearest", "confidence"), [({"name": "ui"}, "high"), (None, "low")], ids=["no imports field", "unreadable"]
)
def test_only_the_nearest_package_json_is_asked(nearest, confidence):
    """Node stops there too. One further up must not answer for it. An
    unreadable one leaves the answer unknown, hence low confidence."""
    packages = {"": {"imports": {"#lib/*": "./src/lib/*"}}, "ui": nearest}
    found = _resolve("#lib/b.ts", ["src/lib/b.ts"], from_path="ui/src/a.ts", packages=packages)
    assert found == (None, "unresolved", confidence)


def test_imports_field_without_any_package_json_is_unresolved():
    assert _resolve("#lib/b.ts", ["src/lib/b.ts"]) == _UNRESOLVED


def test_oversized_imports_fields_are_not_followed():
    """Each of these would make every lookup slow or its result huge."""
    many_patterns = {f"#p{i}/*": "./x/*" for i in range(101)}
    many_branches = {"#d": {str(i): "./d.ts" for i in range(21)}}
    nested: dict = {"default": "./d.ts"}
    for _ in range(20_000):
        nested = {"default": nested}
    files = ["ui/x/a.ts", "ui/d.ts"]
    assert _imports("#p100/a.ts", many_patterns, files) == (None, "unresolved", "low")  # not read at all
    assert _imports("#d", many_branches, files) == _UNRESOLVED
    assert _imports("#d", {"#d": nested}, files) == _UNRESOLVED
    assert _imports("#s/a", {"#s/*": "./" + "*" * 199}, ["ui/" + "a" * 199]) == _UNRESOLVED


def test_imports_fields_at_the_limits_are_followed():
    patterns = {f"#p{i}/*": "./x/*" for i in range(100)}
    branches = {"#d": {str(i): "./d.ts" for i in range(19)}}
    assert _imports("#p99/a.ts", patterns, ["ui/x/a.ts"]) == ("ui/x/a.ts", "resolved", "high")
    assert _imports("#d", branches, ["ui/d.ts"]) == ("ui/d.ts", "resolved", "high")


# --- Review findings, 2026-12-17 -------------------------------------------------


def test_extensionless_path_is_not_taken_over_a_typescript_file():
    """L1: TypeScript does not resolve to a file without an extension."""
    assert _resolve("./tool", ["src/tool", "src/tool.ts"]) == ("src/tool.ts", "resolved", "high")
    assert _resolve("./tool", ["src/tool"]) == (None, "unresolved", "high")


@pytest.mark.parametrize("specifier", ["./b/.", "./b/.."])
def test_specifier_ending_in_a_dot_segment_names_a_directory(specifier):
    files = ["src/b.ts", "src/b/index.ts", "src/index.ts"]
    expected = "src/b/index.ts" if specifier.endswith("/.") else "src/index.ts"
    assert _resolve(specifier, files) == (expected, "resolved", "high")


def test_directory_with_its_own_package_json_is_not_guessed_through():
    """L1: TypeScript reads that package.json first, which this version does not."""
    context = build_context(["src/a.ts", "lib/index.ts", "lib/src/main.ts"], {"lib": {"types": "src/main.ts"}})
    assert resolve_specifier("src/a.ts", "../lib", context) == (None, "unresolved", "low", "workspace")


def test_exact_imports_key_keeps_a_star_in_its_target():
    """L1: only a pattern key substitutes; Node looks for a file named a*.ts."""
    assert _imports("#x", {"#x": "./a*.ts"}, ["ui/a.ts"]) == _UNRESOLVED
    assert _imports("#x", {"#x": "./a*.ts"}, ["ui/a*.ts"]) == ("ui/a*.ts", "resolved", "high")


@pytest.mark.parametrize(
    ("imports", "found"),
    [
        ({"#a/*.js": "./x/*.js", "#a/*": "./y/*"}, "ui/x/b.js"),
        ({"#a/*": "./y/*", "#a/*.js": "./x/*.js"}, "ui/x/b.js"),
    ],
)
def test_equal_prefixes_go_to_the_longer_pattern(imports, found):
    assert _imports("#a/b.js", imports, ["ui/x/b.js", "ui/y/b.js"]) == (found, "resolved", "high")


@pytest.mark.parametrize("target", ["./a//*", "./a/./*", "./a/*/"])
def test_imports_target_with_an_empty_or_dot_segment_is_refused(target):
    assert _imports("#p/x.ts", {"#p/*": target}, ["ui/a/x.ts"]) == _UNRESOLVED


def test_condition_branches_reaching_one_file_with_different_certainty_are_low():
    imports = {"#d": {"import": "./d.js", "default": "./d"}}
    assert _imports("#d", imports, ["ui/d.ts"]) == ("ui/d.ts", "resolved", "low")


@pytest.mark.parametrize("specifier", ["constants/routes", "events/bus", "process/browser", "punycode/", "url/x"])
def test_only_real_builtin_subpaths_are_external(specifier):
    """L2: Node has a fixed list of them; the rest are npm packages or folders."""
    assert _bare(specifier).resolution == "unresolved"


@pytest.mark.parametrize("specifier", ["fs/promises", "path/posix", "util/types", "stream/web", "worker_threads"])
def test_listed_builtin_subpaths_are_external(specifier):
    assert _bare(specifier) == (None, "external", "high", "")


class _CountingDict(dict):
    reads = 0

    def __iter__(self):
        type(self).reads += 1
        return super().__iter__()

    def keys(self):
        type(self).reads += 1
        return super().keys()

    def items(self):
        type(self).reads += 1
        return super().items()


def test_imports_field_is_indexed_once_not_per_lookup():
    """M3: each # lookup used to walk every key, so n keys and n imports took
    time growing with n squared."""
    imports = _CountingDict({f"#k{i}/*": "./x/*" for i in range(50)})
    imports.update({f"#e{i}": "./x.ts" for i in range(5000)})
    context = build_context(["ui/a.ts", "ui/x.ts"], {"ui": {"imports": imports}})
    _CountingDict.reads = 0
    for i in range(2000):
        resolve_specifier("ui/a.ts", f"#e{i}", context)
        resolve_specifier("ui/a.ts", f"#k{i % 50}/y", context)
    assert _CountingDict.reads == 0


def test_context_keeps_only_what_resolution_needs():
    """M4: a package.json can be megabytes; the context should not hold it."""
    context = build_context(["a.ts"], {"": {"name": "a", "scripts": {"x": "y" * 1000}, "dependencies": {"z": "1"}}})
    assert context.packages[""] == PackageSummary(name="a", declared=frozenset({"z"}), imports=None, oversized=False)
    assert "scripts" not in repr(context)


def test_oversized_imports_field_is_flagged_for_a_warning():
    context = build_context(["ui/a.ts"], {"ui": {"imports": {f"#p{i}/*": "./x/*" for i in range(101)}}})
    assert context.packages["ui"].oversized is True


# --- Third review, 2026-12-17 ------------------------------------------------------


@pytest.mark.parametrize("nearest", [None, {"imports": {f"#k{i}": "./x.ts" for i in range(1001)}}])
def test_hash_import_under_a_manifest_that_was_not_read_is_low_confidence(nearest):
    """L3: not reading the manifest says nothing about the import."""
    context = build_context(["ui/a.ts", "ui/x.ts"], {"ui": nearest})
    assert resolve_specifier("ui/a.ts", "#k1", context) == (None, "unresolved", "low", "")


def test_more_keys_than_the_limit_is_oversized():
    context = build_context(["ui/a.ts"], {"ui": {"imports": {f"#k{i}": "./x.ts" for i in range(1001)}}})
    assert context.packages["ui"].oversized is True


def test_pattern_needs_text_where_its_star_is():
    """Node: #lib/ does not match #lib/*, which needs at least one character."""
    assert _imports("#lib/", {"#lib/*": "./src/lib/*"}, ["ui/src/lib/index.ts", "ui/src/lib/.ts"]) == _UNRESOLVED


def test_imports_target_that_climbs_is_invalid_not_an_alias():
    """L4: Node requires ./ at the start of a local target."""
    assert _imports("#x", {"#x": "../x.ts"}, ["x.ts"]) == _UNRESOLVED


# --- R14: a workspace package's own name leads to its entry file -------------
#
# Approved 2026-12-18 after a trial on a TypeScript workspace monorepo left 307
# imports of the workspace's own packages unresolved, so its guide had almost
# no cross-package graph.


def _workspace(specifier, manifest, files, *, directory="packages/core", extra=None):
    packages = {directory: {"name": "@acme/core", **manifest}, **(extra or {})}
    context = build_context(["apps/web/a.ts", *files], packages)
    return resolve_specifier("apps/web/a.ts", specifier, context)


@pytest.mark.parametrize(
    ("manifest", "files", "expected"),
    [
        ({"main": "./src/index.ts"}, ["packages/core/src/index.ts"], "packages/core/src/index.ts"),
        ({"main": "src/index.ts"}, ["packages/core/src/index.ts"], "packages/core/src/index.ts"),
        (
            {"types": "./src/index.ts", "main": "./src/other.ts"},
            ["packages/core/src/index.ts"],
            "packages/core/src/index.ts",
        ),
        ({"module": "./src/esm.ts", "main": "./src/cjs.ts"}, ["packages/core/src/cjs.ts"], "packages/core/src/cjs.ts"),
        (
            {"main": "./lib/index.js"},
            ["packages/core/lib/index.ts", "packages/core/lib/index.js"],
            "packages/core/lib/index.ts",
        ),
        (
            {"exports": "./src/index.ts", "main": "./src/old.ts"},
            ["packages/core/src/index.ts"],
            "packages/core/src/index.ts",
        ),
        ({"exports": {".": "./src/index.ts"}}, ["packages/core/src/index.ts"], "packages/core/src/index.ts"),
        (
            {"exports": {".": {"types": "./src/index.ts", "import": "./src/index.js"}}},
            ["packages/core/src/index.ts"],
            "packages/core/src/index.ts",
        ),
        (
            {"exports": {".": {"import": "./src/i.ts", "default": "./src/d.ts"}}},
            ["packages/core/src/i.ts"],
            "packages/core/src/i.ts",
        ),
        ({"exports": {"default": "./src/index.ts"}}, ["packages/core/src/index.ts"], "packages/core/src/index.ts"),
    ],
)
def test_workspace_package_name_resolves_to_its_entry_file(manifest, files, expected):
    assert _workspace("@acme/core", manifest, files) == (expected, "resolved", "high", "")


def test_workspace_entry_found_only_by_searching_is_low_confidence():
    """Node takes main as written; bundlers and TypeScript go on to search."""
    found = _workspace("@acme/core", {"main": "./src/index"}, ["packages/core/src/index.ts"])
    assert found == ("packages/core/src/index.ts", "resolved", "low", "")


@pytest.mark.parametrize(
    ("manifest", "files"),
    [
        # The entry is build output that was not scanned. Its source is not
        # guessed: nothing says src/index.ts is what dist/index.js was built from.
        ({"main": "./dist/index.js", "types": "./dist/index.d.ts"}, ["packages/core/src/index.ts"]),
        ({"exports": {".": {"types": "./dist/index.d.ts"}}, "main": "./src/index.ts"}, ["packages/core/src/index.ts"]),
        # exports without "." makes the bare name unimportable in Node.
        ({"exports": {"./auth": "./src/auth.ts"}, "main": "./src/index.ts"}, ["packages/core/src/index.ts"]),
        # A condition holding another conditions object depends on the environment.
        ({"exports": {".": {"types": {"x": "./src/index.ts"}}}}, ["packages/core/src/index.ts"]),
        ({}, ["packages/core/index.ts"]),
        ({"main": 3}, ["packages/core/src/index.ts"]),
        ({"main": "../other/index.ts"}, ["packages/other/index.ts"]),
        ({"main": "./node_modules/x/index.ts"}, ["packages/core/node_modules/x/index.ts"]),
        ({"main": "/abs/index.ts"}, ["abs/index.ts"]),
        ({"main": "./"}, ["packages/core/index.ts"]),
        ({"main": "./" + "a" * 300 + ".ts"}, ["packages/core/" + "a" * 300 + ".ts"]),
    ],
)
def test_workspace_entry_that_names_no_scanned_source_stays_unresolved(manifest, files):
    assert _workspace("@acme/core", manifest, files) == (None, "unresolved", "low", "workspace")


def test_workspace_subpath_names_a_file_of_a_package_without_exports():
    """R22. Until 2026-12-21 every subpath stayed unresolved."""
    found = _workspace(
        "@acme/core/auth", {"main": "./src/index.ts"}, ["packages/core/src/index.ts", "packages/core/auth.ts"]
    )
    assert found == ("packages/core/auth.ts", "resolved", "low", "")


# --- Build output to its source (R21) ----------------------------------------------

_CORE_BUILD = AliasTable({}, (), "", None, False, ("packages/core/dist",), "packages/core/src")


def _built(manifest, files, *, specifier="@acme/core", tables=None):
    """Import the package from another one; ``files`` are inside the package."""
    packages = {"packages/core": {"name": "@acme/core", **manifest}}
    scanned = ["apps/web/a.ts", *(f"packages/core/{path}" for path in files)]
    tables = {"packages/core": _CORE_BUILD} if tables is None else tables
    to_path, resolution, confidence, reason = resolve_specifier(
        "apps/web/a.ts", specifier, build_context(scanned, packages, tables)
    )
    return to_path and to_path.removeprefix("packages/core/"), resolution, confidence, reason


_NOT_FOUND = (None, "unresolved", "low", "workspace")


@pytest.mark.parametrize(
    ("manifest", "source"),
    [
        ({"types": "./dist/index.d.ts"}, "src/index.ts"),
        ({"main": "./dist/index.js"}, "src/index.ts"),
        ({"main": "dist/index.js"}, "src/index.tsx"),
        ({"main": "./dist/a/b.mjs"}, "src/a/b.mts"),
        ({"types": "./dist/a.d.mts"}, "src/a.mts"),
        ({"main": "./dist/a.cjs"}, "src/a.cts"),
        ({"types": "./dist/a.d.cts"}, "src/a.cts"),
        ({"exports": {".": {"types": "./dist/index.d.ts", "import": "./dist/index.js"}}}, "src/index.ts"),
        ({"main": "./dist/a.test.js"}, "src/a.test.ts"),
    ],
)
def test_entry_that_is_build_output_leads_to_its_source_with_low_confidence(manifest, source):
    assert _built(manifest, [source]) == (source, "resolved", "low", "")


@pytest.mark.parametrize(
    ("entry", "files"),
    [
        ("./dist/index.mjs", ["src/index.ts"]),
        ("./dist/index.js", ["src/index.ts", "src/index.tsx"]),
        ("./dist/index.js", ["src/index.js"]),
        ("./distant/index.js", ["src/nt/index.ts", "src/ant/index.ts", "src/index.ts", "srcant/index.ts"]),
        ("./dist/index", ["src/index.ts"]),
        ("./dist/index.css", ["src/index.css", "src/index.ts"]),
        ("./dist/deep/index.js", ["src/index.ts"]),
    ],
    ids=[
        "other extension",
        "two sources",
        "javascript",
        "like the directory",
        "no extension",
        "not a script",
        "deeper",
    ],
)
def test_build_output_without_one_typescript_source_stays_unresolved(entry, files):
    assert _built({"main": entry}, files) == _NOT_FOUND


@pytest.mark.parametrize(
    "tables",
    [
        {},
        {"packages/core": _CORE_BUILD._replace(source_root=None)},
        {"packages/core": _CORE_BUILD._replace(outputs=())},
        {"packages": _CORE_BUILD},
    ],
    ids=["no config", "no rootDir", "no outDir", "config of a parent directory"],
)
def test_build_output_is_not_traced_without_both_directories_in_the_packages_own_config(tables):
    """Nothing then says which source it was built from, whatever dist usually means."""
    assert _built({"main": "./dist/index.js"}, ["src/index.ts"], tables=tables) == _NOT_FOUND


def test_build_output_that_was_scanned_is_the_answer_itself():
    assert _built({"main": "./dist/index.js"}, ["src/index.ts", "dist/index.js"]) == (
        "dist/index.js", "resolved", "high", "",
    )  # fmt: skip


def test_declarations_may_have_a_directory_of_their_own():
    tables = {"packages/core": _CORE_BUILD._replace(outputs=("packages/core/types", "packages/core/dist"))}
    for entry in ("./types/index.d.ts", "./dist/index.js"):
        assert _built({"main": entry}, ["src/index.ts"], tables=tables) == ("src/index.ts", "resolved", "low", "")


def test_declarations_inside_the_output_directory_mirror_the_source_from_there():
    """outDir dist, declarationDir dist/types: dist/types/index.d.ts is src/index.ts."""
    outputs = ("packages/core/dist/types", "packages/core/dist")
    tables = {"packages/core": _CORE_BUILD._replace(outputs=outputs)}
    entry = {"types": "./dist/types/index.d.ts"}
    both = ["src/index.ts", "src/types/index.ts"]
    assert _built(entry, both, tables=tables) == ("src/index.ts", "resolved", "low", "")
    assert _built(entry, both[1:], tables=tables) == _NOT_FOUND
    assert _built({"main": "./dist/index.js"}, both, tables=tables) == ("src/index.ts", "resolved", "low", "")


def test_package_at_the_repository_root_may_build_into_its_own_directory():
    table = AliasTable({}, (), "", None, False, ("",), "src")
    context = build_context(["a.ts", "src/index.ts"], {"": {"name": "app", "main": "./index.js"}}, {"": table})
    assert resolve_specifier("a.ts", "app", context) == ("src/index.ts", "resolved", "low", "")


@pytest.mark.parametrize(
    ("entry", "files", "packages"),
    [
        ("./lib", ["lib/index.ts"], {"packages/core/lib": {"type": "module"}}),
        ("./x", ["x.js", "x/index.ts"], {}),
    ],
    ids=["directory with a package.json", "beside a javascript file"],
)
def test_entry_that_names_a_directory_leads_to_its_index(entry, files, packages):
    """As before R22. TypeScript gives the same file for a package it reaches by name."""
    found = _workspace("@acme/core", {"main": entry}, [f"packages/core/{path}" for path in files], extra=packages)
    assert found == (f"packages/core/{files[-1]}", "resolved", "low", "")


def test_source_may_be_the_package_directory_itself():
    tables = {"packages/core": _CORE_BUILD._replace(source_root="packages/core")}
    assert _built({"main": "./dist/index.js"}, ["index.ts"], tables=tables) == ("index.ts", "resolved", "low", "")


# --- Which file package.json names, as TypeScript reads it (R14, 2026-12-21) -------


@pytest.mark.parametrize(
    ("manifest", "files", "expected"),
    [
        ({"exports": {".": {"import": "./i.ts", "types": "./t.ts"}}}, ["i.ts", "t.ts"], "i.ts"),
        ({"exports": {"default": "./d.ts", "import": "./i.ts"}}, ["d.ts", "i.ts"], "d.ts"),
        ({"exports": {"browser": "./b.ts", "require": "./r.ts", "import": "./i.ts"}}, ["b.ts", "i.ts", "r.ts"], "i.ts"),
        ({"exports": {"import": "./i.ts", "node": "./n.ts"}}, ["i.ts", "n.ts"], "i.ts"),
        ({"exports": {"types": "./t.ts", "import": {"default": "./i.ts"}}}, ["i.ts", "t.ts"], "t.ts"),
        ({"main": "./m.ts", "types": "./t.ts", "typings": "./s.ts"}, ["m.ts", "s.ts", "t.ts"], "s.ts"),
        ({"module": "./e.ts", "main": "./m.ts"}, ["e.ts", "m.ts"], "m.ts"),
        ({"types": 3, "typings": "", "main": "./m.ts"}, ["m.ts"], "m.ts"),
        ({"main": "./lib.js"}, ["lib.js"], "lib.js"),
        ({"main": "./lib.js"}, ["index.js", "lib.js"], "lib.js"),
        ({"main": "./index.js"}, ["index.d.ts", "index.js"], "index.d.ts"),
        ({"main": "./lib.mjs"}, ["lib.d.mts", "lib.mjs"], "lib.d.mts"),
        ({"main": "./theme.css"}, ["theme.css"], "theme.css"),
        ({"exports": "./theme.css"}, ["index.ts", "theme.css"], "theme.css"),
        ({"exports": {"import": "./i.mjs", "default": "./d.cjs"}}, ["d.cjs", "i.mjs"], "i.mjs"),
        ({"exports": {"import": "./i.js", "default": "./i.js"}}, ["i.js"], "i.js"),
        ({"exports": "./i.ts", "typesVersions": {"*": {"*": ["./ts/*"]}}}, ["i.ts"], "i.ts"),
    ],
    ids=[
        "first condition", "default first", "conditions that do not apply", "node second", "nested second",
        "typings before types", "main before module", "fields that hold no name", "javascript", "javascript index",
        "declaration beside javascript", "declaration of a .mjs", "stylesheet", "stylesheet of exports",
        "two javascript files", "same file twice", "typesVersions beside exports",
    ],
)  # fmt: skip
def test_entry_is_the_file_typescript_reads(manifest, files, expected):
    assert _built(manifest, files, tables={}) == (expected, "resolved", "high", "")


@pytest.mark.parametrize(
    ("manifest", "files"),
    [
        ({"exports": {".": "./src/index"}}, ["src/index.ts"]),
        ({"exports": "./src"}, ["src/index.ts"]),
        ({"exports": "src/index.ts"}, ["src/index.ts"]),
        ({"exports": {".": {"import": "src/index.ts"}}}, ["src/index.ts"]),
        ({"exports": {"node": "./n.ts", "default": "./d.ts"}}, ["d.ts", "n.ts"]),
        ({"exports": {"types@>=5": "./new.ts", "types": "./old.ts"}}, ["new.ts", "old.ts"]),
        ({"exports": {"import": None, "default": "./d.ts"}}, ["d.ts"]),
        ({"exports": {"import": "./i.js", "default": "./d.ts"}}, ["d.ts", "i.js"]),
        ({"exports": {"import": "./i.js", "default": {"import": "./d.ts"}}}, ["d.ts", "i.js"]),
        ({"types": "./lib.js"}, ["lib.js"]),
        ({"types": "./theme.css"}, ["theme.css"]),
        ({"main": "./lib.js"}, ["index.ts", "lib.js"]),
        ({"main": "./theme.css"}, ["index.d.ts", "theme.css"]),
        ({"main": "./lib.ts", "typesVersions": {"*": {"*": ["./ts/*"]}}}, ["lib.ts", "ts/lib.ts"]),
        ({"types": "./gone.d.ts", "main": "./lib.ts"}, ["lib.ts"]),
    ],
    ids=[
        "no extension", "directory", "without ./", "condition without ./", "node first", "versioned types first",
        "null first", "typescript in a later condition", "nested later condition", "types names javascript",
        "types names a stylesheet", "typescript index beside javascript", "typescript index beside a stylesheet",
        "typesVersions", "types not scanned",
    ],
)  # fmt: skip
def test_entry_typescript_may_read_elsewhere_stays_unresolved(manifest, files):
    assert _built(manifest, files, tables={}) == _NOT_FOUND


@pytest.mark.parametrize(
    ("entry", "files", "expected"),
    [("./e.ts", ["e.ts"], "e.ts"), ("./e", ["e.ts"], "e.ts"), ("./index.js", ["index.ts"], "index.ts")],
    ids=["exact", "searched", "the index itself"],
)
def test_module_field_alone_leads_to_a_file_with_low_confidence(entry, files, expected):
    """Owner ruling 2026-12-21: bundlers read ``module`` and TypeScript never does."""
    assert _built({"module": entry}, files, tables={}) == (expected, "resolved", "low", "")


@pytest.mark.parametrize("index", ["index.ts", "index.d.ts", "index.js"])
def test_module_field_beside_an_index_file_is_not_followed(index):
    """TypeScript takes that index, so the two disagree."""
    assert _built({"module": "./e.ts"}, ["e.ts", index], tables={}) == _NOT_FOUND


@pytest.mark.parametrize(
    ("specifier", "file"),
    [("./b.jsx", "ui/b.ts"), ("./b.jsx", "ui/b.d.ts"), ("./b.mjs", "ui/b.d.mts"), ("./b.cjs", "ui/b.d.cts")],
)
def test_typescript_file_beside_a_script_of_its_name_is_the_one_read(specifier, file):
    script = "ui/" + specifier[2:]
    context = build_context(["ui/a.ts", file, script], {})
    assert resolve_specifier("ui/a.ts", specifier, context) == (file, "resolved", "high", "")


# --- Subpaths of workspace packages (R22) ------------------------------------------

_MAIN = {"main": "./src/index.ts"}


@pytest.mark.parametrize(
    ("subpath", "manifest", "file", "confidence"),
    [
        ("auth.js", _MAIN, "auth.ts", "high"),
        ("styles.css", _MAIN, "styles.css", "high"),
        ("src/schema/index", _MAIN, "src/schema/index.ts", "low"),
        ("src/schema", _MAIN, "src/schema/index.ts", "low"),
        ("dist/auth.js", _MAIN, "src/auth.ts", "low"),
        ("auth", {"exports": {"./auth": "./src/auth.ts"}}, "src/auth.ts", "high"),
        ("auth", {"exports": {"./auth": {"types": "./src/a.ts", "import": "./b.js"}}}, "src/a.ts", "high"),
        ("auth", {"exports": {"./auth": {"types": "./dist/auth.d.ts"}}}, "src/auth.ts", "low"),
        ("a/b", {"exports": {"./a/b": "./src/b.ts"}}, "src/b.ts", "high"),
        ("auth", {"exports": {"./auth": {"import": "./src/i.ts", "types": "./src/a.ts"}}}, "src/i.ts", "high"),
    ],
)  # fmt: skip
def test_workspace_subpath_leads_to_a_file_of_the_package(subpath, manifest, file, confidence):
    assert _built(manifest, [file], specifier=f"@acme/core/{subpath}") == (file, "resolved", confidence, "")


@pytest.mark.parametrize(
    ("subpath", "manifest", "files"),
    [
        ("src/auth", {"exports": {"./auth": "./src/auth.ts"}}, ["src/auth.ts"]),
        ("auth", {"exports": "./src/index.ts"}, ["auth.ts"]),
        ("auth", {"exports": {"types": "./src/index.ts"}}, ["auth.ts"]),
        ("auth", {"exports": {"./auth": None}}, ["auth.ts"]),
        ("auth", {"exports": {"./auth": "../other/auth.ts"}}, ["../other/auth.ts"]),
        ("auth", {"exports": {"./auth": "auth.ts"}}, ["auth.ts", "th.ts"]),
        ("auth", {"exports": {"auth": "./auth.ts", ".": "./x.ts"}}, ["auth.ts"]),
        ("auth", {"exports": {"./auth": "./src/auth"}}, ["src/auth.ts"]),
        ("auth", {"exports": {"./auth": "./src/auth"}}, ["src/auth/index.ts"]),
        ("auth", {"exports": {"./*": "./*.ts"}}, ["auth.ts"]),
        ("*", {"exports": {"./*": "./auth.ts"}}, ["auth.ts"]),
        ("auth", {"exports": None, **_MAIN}, ["src/index.ts"]),
        ("x", _MAIN, ["x.js", "x/index.ts"]),
        ("../other/x", _MAIN, ["../other/x.ts"]),
        ("", _MAIN, ["index.ts"]),
        ("node_modules/y", _MAIN, ["node_modules/y.ts"]),
        ("auth", {"typesVersions": {"*": {"*": ["./src/*"]}}, **_MAIN}, ["auth.ts"]),
        ("auth", {"exports": {"./auth": "./auth.ts", "import": "./i.ts"}}, ["auth.ts", "i.ts"]),
        ("auth", {"exports": {"./auth": {"import": "./i.js", "default": "./d.ts"}}}, ["d.ts", "i.js"]),
        ("k1000", {"exports": {f"./k{index}": f"./k{index}.ts" for index in range(1001)}}, ["k1000.ts"]),
    ],
    ids=[
        "file not in exports", "exports is one file", "exports is conditions", "null", "outside the package",
        "target without ./", "key without ./", "target without extension", "target is a directory",
        "pattern", "star itself", "null exports", "javascript first", "climbs", "slash only", "node_modules",
        "typesVersions", "subpaths and conditions mixed", "typescript in a later condition", "too many exports",
    ],
)  # fmt: skip
def test_workspace_subpath_that_is_not_certain_stays_unresolved(subpath, manifest, files):
    assert _built(manifest, files, specifier=f"@acme/core/{subpath}") == _NOT_FOUND


def test_subpath_that_is_a_package_of_its_own_is_left_alone():
    """TypeScript reads that package.json before any index file."""
    packages = {"core": {"name": "@acme/core"}, "core/sub": {"main": "./lib.ts"}}
    context = build_context(["a.ts", "core/sub/index.ts", "core/sub/lib.ts"], packages)
    assert resolve_specifier("a.ts", "@acme/core/sub", context) == _NOT_FOUND


def test_subpath_of_a_name_two_packages_share_is_not_resolved():
    context = build_context(["a.ts", "x/b.ts", "y/b.ts"], {"x": {"name": "core"}, "y": {"name": "core"}})
    assert resolve_specifier("a.ts", "core/b", context) == _NOT_FOUND


@pytest.mark.parametrize("files", [["n.ts", "b.ts"], ["b.ts"], []], ids=["two files", "one file", "none"])
def test_imports_entry_with_unlike_workspace_targets_is_a_limit_and_not_a_finding(files):
    packages = {
        "ui": {"imports": {"#x": {"node": "@acme/core/n", "default": "@acme/core/b"}}},
        "core": {"name": "@acme/core"},
    }
    context = build_context(["ui/a.ts", *(f"core/{path}" for path in files)], packages)
    assert resolve_specifier("ui/a.ts", "#x", context) == _NOT_FOUND


def test_registry_prefix_does_not_lead_to_the_workspace_copy():
    assert _built(_MAIN, ["auth.ts"], specifier="npm:@acme/core/auth") == _NOT_FOUND


def test_two_packages_with_one_name_are_not_resolved():
    extra = {"packages/copy": {"name": "@acme/core", "main": "./src/index.ts"}}
    files = ["packages/core/src/index.ts", "packages/copy/src/index.ts"]
    assert _workspace("@acme/core", {"main": "./src/index.ts"}, files, extra=extra) == (
        None,
        "unresolved",
        "low",
        "workspace",
    )


def test_workspace_package_at_the_repository_root_resolves():
    found = _workspace("@acme/core", {"main": "./src/index.ts"}, ["src/index.ts"], directory="")
    assert found == ("src/index.ts", "resolved", "high", "")


@pytest.mark.parametrize("specifier", ["npm:@acme/core", "npm:@acme/core@1.2.0"])
def test_npm_prefixed_workspace_name_is_not_followed_to_the_local_package(specifier):
    """npm:name names the registry package, so the workspace copy may not be it."""
    found = _workspace(specifier, {"main": "./src/index.ts"}, ["packages/core/src/index.ts"])
    assert found == (None, "unresolved", "low", "workspace")


# --- tsconfig path aliases (R15) ------------------------------------------------


def _table(paths=None, *, paths_base="ui", base_url=None):
    """``paths`` as ``tsconfig.py`` delivers it, best pattern first."""
    paths = paths or {}
    patterns = [(*name.split("*"), tuple(targets)) for name, targets in paths.items() if "*" in name]
    patterns.sort(key=lambda pattern: len(pattern[0]), reverse=True)
    exact = {name: tuple(targets) for name, targets in paths.items() if "*" not in name}
    return AliasTable(exact, tuple(patterns), base_url or paths_base, base_url, False)


_ALIASED_WORKSPACE = {
    "": {"devDependencies": {"zod": "1"}},
    "ui": {"imports": {"#x": "./src/imported.ts"}},
    "core": {"name": "@acme/core", "main": "./src/index.ts"},
}
_AT_SRC = {"@/*": ["./src/*"]}
_ALIAS = (None, "unresolved", "low", "alias")


def _aliased(specifier, files, paths=None, *, base_url=None, from_path="ui/src/a.ts", tables=None):
    tables = {"ui": _table(paths or _AT_SRC, base_url=base_url), **(tables or {})}
    context = build_context([from_path, *files], _ALIASED_WORKSPACE, tables)
    return tuple(resolve_specifier(from_path, specifier, context))


@pytest.mark.parametrize(
    ("specifier", "files", "paths", "expected"),
    [
        ("@/lib/x", ["ui/src/lib/x.ts", "src/lib/x.ts"], None, "ui/src/lib/x.ts"),
        ("@/lib/x.js", ["ui/src/lib/x.ts"], None, "ui/src/lib/x.ts"),
        ("@/lib", ["ui/src/lib/index.tsx"], None, "ui/src/lib/index.tsx"),
        ("@/styles.css", ["ui/src/styles.css"], None, "ui/src/styles.css"),
        ("@/ui/b", ["ui/src/ui/b.ts", "ui/kit/b.ts"], {**_AT_SRC, "@/ui/*": ["./kit/*"]}, "ui/kit/b.ts"),
        ("@app", ["ui/src/app.ts"], {"@app": ["./src/app.ts"], "@*": ["./src/*"]}, "ui/src/app.ts"),
        ("@acme/core/auth", ["core/src/auth.ts"], {"@acme/core/*": ["../core/src/*"]}, "core/src/auth.ts"),
        ("@/x", ["ui/src/x.ts"], {"@/*": ["./generated/*", "./src/*"]}, "ui/src/x.ts"),
        ("@/x", ["ui/src/x.ts"], {"@/*": ["./src/*", "./src/x"]}, "ui/src/x.ts"),
        ("#/x", ["ui/src/x.ts"], {"#/*": ["./src/*"]}, "ui/src/x.ts"),
        ("@/x.gen", ["ui/out/x.ts"], {"@/*.gen": ["./out/*"]}, "ui/out/x.ts"),
        ("@/x", ["ui/x/*.ts", "ui/x/x.ts"], {"@/*": ["./*/*"]}, "ui/x/*.ts"),
    ],
    ids=[
        "under the target", "js extension", "index file", "not typescript", "longest text first", "exact name first",
        "workspace subpath", "second target", "two targets one file", "hash name", "text after the star",
        "only the first star",
    ],
)  # fmt: skip
def test_alias_leads_to_a_scanned_file_with_low_confidence(specifier, files, paths, expected):
    assert _aliased(specifier, files, paths) == (expected, "resolved", "low", "")


@pytest.mark.parametrize(
    ("specifier", "files", "paths"),
    [
        ("@/missing", [], None),
        ("@app/x", [], {"@app/*": ["./src/app/*"]}),
        ("@/x", ["ui/a/x.ts", "ui/b/x.ts"], {"@/*": ["./a/*", "./b/*"]}),
        ("@/../../../../x", ["x.ts"], None),
        ("@/x", ["ui/src/x.ts"], {"@/*": []}),
        ("@/", ["ui/src/index.ts"], None),
    ],
    ids=["missing", "looks like a package", "two files", "outside the repository", "no usable target", "no name"],
)
def test_alias_that_does_not_lead_to_one_scanned_file_is_counted_as_an_alias(specifier, files, paths):
    assert _aliased(specifier, files, paths) == _ALIAS


@pytest.mark.parametrize(
    ("specifier", "expected"),
    [("zod", (None, "third_party", "high", "")), ("left-pad", (None, "unresolved", "high", ""))],
)
def test_catch_all_rule_that_leads_nowhere_changes_nothing(specifier, expected):
    assert _aliased(specifier, [], {"*": ["./types/*"]}) == expected


@pytest.mark.parametrize(
    "paths",
    [{"@acme/core": ["../core/src/index.ts"]}, {"@acme/*": ["../*/src"]}, {"@acme/*": ["../*/src", "../*/dist"]}],
    ids=["exact", "pattern", "source and build output"],
)
def test_alias_that_agrees_with_a_package_entry_does_not_weaken_it(paths):
    """package.json proves the edge by itself, so it stays as certain as it was."""
    files = ["core/src/index.ts", "core/dist/index.d.ts"]
    assert _aliased("@acme/core", files, paths) == ("core/src/index.ts", "resolved", "high", "")


@pytest.mark.parametrize(
    ("specifier", "files"),
    [
        ("@acme/core/auth", ["core/src/auth.ts", "core/auth.ts"]),
        ("@acme/core/auth.js", ["core/src/auth.ts", "core/auth.ts"]),
        ("@acme/core/auth", ["core/src/auth.js", "core/auth.ts"]),
    ],
    ids=["two files", "named exactly", "javascript first"],
)
def test_package_file_that_an_alias_reaches_only_second_is_not_taken(specifier, files):
    """The alias leads to its first target, so agreeing on a later one proves nothing."""
    core = {"": {}, "ui": {}, "core": {"name": "@acme/core"}}
    context = build_context(["ui/a.ts", *files], core, {"ui": _table({"@acme/core/*": ["../core/src/*", "../core/*"]})})
    assert resolve_specifier("ui/a.ts", specifier, context) == _ALIAS


@pytest.mark.parametrize("beside", ["ui/a/x.js", "ui/a/x.jsx", "ui/a/x.tsx"])
@pytest.mark.parametrize(("specifier", "targets"), [("@/x.ts", ["./a/*", "./b/*"]), ("@/x", ["./a/x.ts", "./b/*.ts"])])
def test_missing_ts_file_beside_another_of_its_name_hides_the_later_targets(beside, specifier, targets):
    """TypeScript reads x.ts as x with any extension once x.ts is not there."""
    assert _aliased(specifier, [beside, "ui/b/x.ts"], {"@/*": targets}) == _ALIAS


def test_javascript_file_an_alias_leads_to_hides_the_package_file():
    core = {"ui": {}, "core": {"name": "@acme/core"}}
    files = ["ui/a.ts", "core/src/auth.js", "core/auth.ts"]
    context = build_context(files, core, {"ui": _table({"@acme/core/*": ["../core/src/*"]})})
    assert resolve_specifier("ui/a.ts", "@acme/core/auth", context) == _ALIAS


def test_package_entry_that_an_alias_reaches_only_second_is_not_taken():
    files = ["core/src/main.ts", "core/src/index.ts"]
    paths = {"@acme/core": ["../core/src/main.ts", "../core/src/index.ts"]}
    assert _aliased("@acme/core", files, paths) == _ALIAS


def test_alias_to_the_package_itself_comes_before_its_later_targets():
    """TypeScript then reads its package.json, so the entry is the answer."""
    files = ["core/src/index.ts", "core/src/other.ts"]
    paths = {"@acme/core": ["../core", "../core/src/other.ts"]}
    assert _aliased("@acme/core", files, paths) == ("core/src/index.ts", "resolved", "high", "")
    assert _aliased("@acme/core", files[1:], paths) == _ALIAS


@pytest.mark.parametrize(
    ("manifest", "files", "expected"),
    [
        ({"exports": "./x.ts"}, ["core/x.ts"], ("core/x.ts", "resolved", "high", "")),
        ({"exports": "./x.ts", "main": "./x"}, ["core/x.ts"], ("core/x.ts", "resolved", "high", "")),
        ({"exports": "./x.ts", "main": "./y.ts"}, ["core/x.ts", "core/y.ts"], _ALIAS),
        ({"exports": "./x.ts"}, ["core/index.ts", "core/x.ts"], _ALIAS),
        ({"exports": "./x.ts"}, ["core/index.js", "core/x.ts"], _ALIAS),
        ({"exports": "./x.ts", "typesVersions": {}}, ["core/x.ts"], _ALIAS),
        ({"main": "./lib"}, ["core/lib.js", "core/lib/index.ts"], _ALIAS),
        ({"module": "./x.ts"}, ["core/x.ts"], ("core/x.ts", "resolved", "low", "")),
    ],
    ids=[
        "exports only", "main agrees", "main differs", "index", "javascript index", "typesVersions",
        "javascript beside a directory", "module only",
    ],
)  # fmt: skip
def test_alias_to_the_package_directory_ignores_its_exports(manifest, files, expected):
    """TypeScript reads ``exports`` only for a package it finds by name."""
    packages = {"ui": {}, "core": {"name": "@acme/core", **manifest}}
    context = build_context(["ui/a.ts", *files], packages, {"ui": _table({"@acme/core": ["../core"]})})
    assert resolve_specifier("ui/a.ts", "@acme/core", context) == expected


@pytest.mark.parametrize("extra", [{}, {"exports": {".": {"import": "./dist/index.js"}}}], ids=["main", "exports too"])
def test_alias_to_the_directory_of_a_built_package_leads_to_its_source(extra):
    packages = {"ui": {}, "packages/core": {"name": "@acme/core", "main": "./dist/index.js", **extra}}
    tables = {"ui": _table({"@acme/core": ["../packages/core"]}), "packages/core": _CORE_BUILD}
    context = build_context(["ui/a.ts", "packages/core/src/index.ts"], packages, tables)
    found = resolve_specifier("ui/a.ts", "@acme/core", context)
    assert found == ("packages/core/src/index.ts", "resolved", "low", "")


def test_alias_to_a_missing_ts_file_beside_its_declaration_is_not_the_package_entry():
    files = ["core/src/main.ts", "core/src/index.d.ts"]
    packages = {"ui": {}, "core": {"name": "@acme/core", "main": "./src/main.ts"}}
    table = _table({"@acme/core": ["../core/src/index.ts"]})
    context = build_context(["ui/a.ts", *files], packages, {"ui": table})
    assert resolve_specifier("ui/a.ts", "@acme/core", context) == _ALIAS


def test_alias_to_another_package_hides_what_comes_after_it():
    """TypeScript reads that package.json, which this version does not for an alias."""
    packages = {
        "ui": {},
        "core": {"name": "@acme/core", "exports": {"./sub": "./src/a.ts"}},
        "core/sub": {"main": "./b.ts"},
    }
    files = ["ui/a.ts", "core/src/a.ts", "core/sub/b.ts", "ui/sub.ts"]
    for targets in (["../core/*"], ["../core/*", "./*"]):
        context = build_context(files, packages, {"ui": _table({"@acme/core/*": targets})})
        assert resolve_specifier("ui/a.ts", "@acme/core/sub", context) == _ALIAS


def test_catch_all_rule_that_leads_to_javascript_leaves_a_declared_package_alone():
    assert _aliased("zod", ["ui/types/zod.js"], {"*": ["./types/*"]}) == (None, "third_party", "high", "")


def test_alias_that_disagrees_with_a_package_entry_is_followed():
    files = ["core/src/index.ts", "core/next/index.ts"]
    result = _aliased("@acme/core", files, {"@acme/core": ["../core/next"]})
    assert result == ("core/next/index.ts", "resolved", "low", "")


@pytest.mark.parametrize("first", ["ui/a/x.js", "ui/a/x.jsx", "ui/a/x/index.js"])
def test_javascript_file_in_an_earlier_target_hides_the_later_ones(first):
    """With allowJs it is where the import leads. Javascript is not followed here."""
    paths = {"@/*": ["./a/*", "./b/*"]}
    assert _aliased("@/x", [first, "ui/b/x.ts"], paths) == _ALIAS
    assert _aliased("@/x", ["ui/a/x.ts", first.replace("/a/", "/b/")], paths) == ("ui/a/x.ts", "resolved", "low", "")


@pytest.mark.parametrize("script", ["ui/src/x.js", "ui/src/x.jsx"])
def test_javascript_file_hides_the_index_of_a_directory_of_the_same_name(script):
    """TypeScript takes the file. Without it the index is the answer."""
    assert _aliased("@/x", [script, "ui/src/x/index.ts"]) == _ALIAS
    assert _aliased("@/x", ["ui/src/x/index.ts"]) == ("ui/src/x/index.ts", "resolved", "low", "")


def test_target_written_with_an_extension_names_that_very_file():
    """An import of x.js finds x.ts, but a rule that says x.js means x.js."""
    files = ["ui/src/x.js", "ui/src/x.ts"]
    assert _aliased("@/x", files, {"@/*": ["./src/*.js"]}) == ("ui/src/x.js", "resolved", "low", "")
    assert _aliased("@/x.js", files) == ("ui/src/x.ts", "resolved", "low", "")
    assert _aliased("@/x", files[1:], {"@/*": ["./src/*.js"]}) == ("ui/src/x.ts", "resolved", "low", "")


def test_rule_for_a_whole_package_leaves_it_to_the_package_entry():
    """TypeScript reads that package.json too, and R14 already follows it."""
    result = _aliased("@acme/core", ["core/src/index.ts", "core/index.ts"], {"@acme/core": ["../core"]})
    assert result == ("core/src/index.ts", "resolved", "high", "")


@pytest.mark.parametrize("paths", [{"components/*": ["./gone/*"]}, {"*": ["./gone/*"]}], ids=["own rule", "catch-all"])
def test_base_url_is_not_tried_once_a_rule_matched(paths):
    """TypeScript stops at the rule, so an edge here would be a false one
    (comparison with TypeScript 6.0.3, 2026-12-21)."""
    to_path, resolution, *_rest = _aliased("components/x", ["ui/src/components/x.ts"], paths, base_url="ui/src")
    assert (to_path, resolution) == (None, "unresolved")


@pytest.mark.parametrize(("specifier", "base_url"), [("@/kit/", None), ("kit/", "ui/src")], ids=["rule", "baseUrl"])
def test_trailing_slash_names_a_directory_and_never_a_file(specifier, base_url):
    both = ["ui/src/kit.ts", "ui/src/kit/index.ts"]
    assert _aliased(specifier, both, base_url=base_url)[0] == "ui/src/kit/index.ts"
    assert _aliased(specifier, both[:1], base_url=base_url)[0] is None


def test_base_url_finds_what_no_rule_matches():
    assert _aliased("components/x", ["ui/src/components/x.tsx"], base_url="ui/src") == (
        "ui/src/components/x.tsx", "resolved", "low", "",
    )  # fmt: skip
    assert _aliased("components/x", [], base_url="ui/src") == (None, "unresolved", "high", "")


@pytest.mark.parametrize("specifier", ["fs", "node:fs", "fs/promises"])
def test_node_builtin_is_never_an_alias(specifier):
    files = ["ui/src/fs.ts", "ui/src/fs/promises.ts", "ui/src/node:fs.ts"]
    assert _aliased(specifier, files, {"*": ["./src/*"]}, base_url="ui/src") == (None, "external", "high", "")


@pytest.mark.parametrize("specifier", ["npm:x", "jsr:x", "virtual:x"])
def test_name_with_a_scheme_is_never_an_alias(specifier):
    without = tuple(resolve_specifier("ui/src/a.ts", specifier, build_context(["ui/src/a.ts"], _ALIASED_WORKSPACE)))
    assert _aliased(specifier, [f"ui/src/{specifier}.ts"], {"*": ["./src/*"]}) == without


def test_package_imports_field_is_tried_before_an_alias():
    """Node reads it at run time; the config only guides the type checker."""
    files = ["ui/src/imported.ts", "ui/src/x.ts"]
    assert _aliased("#x", files, {"#x": ["./src/x.ts"]}) == ("ui/src/imported.ts", "resolved", "high", "")


def test_nearest_config_governs_even_without_aliases():
    files = ["ui/src/lib/x.ts"]
    result = _aliased("@/lib/x", files, from_path="ui/test/deep/b.ts", tables={"ui/test": _table()})
    assert result == _ALIAS


@pytest.mark.parametrize(
    ("from_path", "expected"), [("ui/src/deep/a.ts", "ui"), ("ui/a.ts", "ui"), ("other/a.ts", ""), ("a.ts", "")]
)
def test_governing_config_is_the_nearest_one_above(from_path, expected):
    assert governing_config(from_path, build_context([], {}, {"ui": _table(), "": _table()})) == expected


def test_file_above_every_config_has_none():
    assert governing_config("a.ts", build_context([], {}, {"ui": _table()})) is None


# --- Imports written in JavaScript files -----------------------------------------


def _from_js(specifier, files, *, from_path="src/a.js", packages=None, aliases=None):
    context = script_context(build_context([from_path, *files], packages or {}, aliases))
    result = resolve_specifier(from_path, specifier, context)
    return result.to_path, result.resolution, result.confidence


@pytest.mark.parametrize(
    ("specifier", "files", "expected"),
    [
        ("./b", ["src/b.js", "src/b.json", "src/b.ts", "src/b/index.js"], "src/b.js"),
        ("./b", ["src/b.json", "src/b.jsx", "src/b/index.js"], "src/b.json"),
        ("./b", ["src/b.jsx"], "src/b.jsx"),
        ("./b", ["src/b.ts"], "src/b.ts"),
        ("./b", ["src/b/index.js", "src/b/index.ts"], "src/b/index.js"),
        ("./b", ["src/b.d.ts", "src/b/index.js"], "src/b/index.js"),
        ("./b/", ["src/b.js", "src/b/index.js"], "src/b/index.js"),
        ("./b.js", ["src/b.js", "src/b.ts", "src/b.d.ts"], "src/b.js"),
        ("./b.js", ["src/b.ts"], "src/b.ts"),
        ("./b.mjs", ["src/b.mjs", "src/b.mts"], "src/b.mjs"),
        ("./b.cjs", ["src/b.cjs"], "src/b.cjs"),
        ("./b.test", ["src/b.test.js"], "src/b.test.js"),
        ("./cli", ["src/cli", "src/cli.js"], "src/cli"),
        ("..", ["index.js"], "index.js"),
    ],
)
def test_relative_import_in_javascript_follows_the_order_of_node(specifier, files, expected):
    assert _from_js(specifier, files) == (expected, "resolved", "high")


@pytest.mark.parametrize("files", [[], ["src/b.d.ts"], ["src/b.mjs"], ["src/b/index.d.ts"]])
def test_javascript_import_that_node_cannot_follow_is_unresolved(files):
    assert _from_js("./b", files) == (None, "unresolved", "high")


@pytest.mark.parametrize(
    ("manifest", "files", "expected"),
    [
        ({"main": "./lib.js", "types": "./lib.d.ts"}, ["lib.js", "lib.d.ts"], ("lib.js", "high")),
        ({"main": "lib"}, ["lib.js", "lib/index.js"], ("lib.js", "low")),
        ({"main": "./lib.js"}, ["lib.js", "index.js"], ("lib.js", "high")),
        ({}, ["index.js", "index.d.ts"], ("index.js", "high")),
        ({"exports": {"types": "./i.d.ts", "default": "./i.js"}}, ["i.d.ts", "i.js"], ("i.js", "high")),
        ({"exports": {"import": "./i.js", "require": "./i.js"}}, ["i.js"], ("i.js", "high")),
        ({"exports": {"import": "./i.js"}}, ["i.js"], ("i.js", "high")),
    ],
    ids=[
        "types beside main",
        "main without extension",
        "index beside main",
        "no main",
        "types condition",
        "one file",
        "import only",
    ],
)
def test_javascript_import_of_a_workspace_package_finds_the_file_node_runs(manifest, files, expected):
    packages = {"lib": {"name": "@acme/lib", **manifest}}
    path, confidence = expected
    found = _from_js("@acme/lib", [f"lib/{name}" for name in files], packages=packages)
    assert found == (f"lib/{path}", "resolved", confidence)


@pytest.mark.parametrize("other", ["require", "default"])
@pytest.mark.parametrize("key", [".", "./sub"])
def test_package_with_another_file_for_require_is_not_followed_from_javascript(key, other):
    """import and require() lead to different files, and which one was written is
    not recorded."""
    packages = {"lib": {"name": "lib", "exports": {key: {"import": "./i.js", other: "./r.js"}}}}
    specifier = "lib" if key == "." else "lib/sub"
    assert _from_js(specifier, ["lib/i.js", "lib/r.js"], packages=packages) == (None, "unresolved", "low")


def test_javascript_import_below_a_package_name_adds_the_extension():
    packages = {"lib": {"name": "lib"}}
    assert _from_js("lib/util/x", ["lib/util/x.js"], packages=packages) == ("lib/util/x.js", "resolved", "low")


def test_javascript_import_of_a_package_directory_reads_main_and_never_exports():
    """What the tests of a CommonJS library do: require("../")."""
    packages = {"": {"name": "acme", "main": "./lib/m.js", "exports": "./other.js"}}
    files = ["lib/m.js", "other.js", "index.js"]
    for specifier in ("..", "../"):
        assert _from_js(specifier, files, from_path="test/a.js", packages=packages) == ("lib/m.js", "resolved", "high")


def test_names_that_are_no_file_mean_the_same_in_javascript():
    packages = {"": {"dependencies": {"express": "4"}}}
    assert _from_js("express", [], packages=packages) == (None, "third_party", "high")
    assert _from_js("fs", []) == (None, "external", "high")


def test_the_view_for_javascript_leaves_the_one_for_typescript_alone():
    context = build_context(["src/a.ts", "src/b.d.ts", "src/b/index.js"], {})
    script_context(context)
    assert resolve_specifier("src/a.ts", "./b", context).to_path == "src/b.d.ts"


# --- Expanded imports targets, 2026-12-22 --------------------------------------------


def test_imports_target_that_would_expand_past_the_limit_is_left_unresolved():
    """Every star takes the whole matched text, so a short target can expand to
    tens of kilobytes. The file it would name is scanned, and still not taken."""
    specifier = "#" + "a" * 199
    expanded = "ui/" + "a" * (199 * 150) + ".ts"
    assert _imports(specifier, {"#*": "./" + "*" * 150 + ".ts"}, [expanded]) == _UNRESOLVED


@pytest.mark.parametrize(
    ("matched", "expected"),
    [(995, ("ui/" + "a" * 995 + ".ts", "resolved", "high")), (996, _UNRESOLVED)],
    ids=["exactly 1000 characters", "1001 characters"],
)
def test_expanded_imports_target_of_up_to_1000_characters_is_followed(matched, expected):
    assert _imports("#" + "a" * matched, {"#*": "./*.ts"}, ["ui/" + "a" * matched + ".ts"]) == expected


def test_ordinary_imports_pattern_still_resolves_beside_the_expansion_limit():
    imports = {"#utils/*": "./src/utils/*.js"}
    assert _imports("#utils/x", imports, ["ui/src/utils/x.js"]) == ("ui/src/utils/x.js", "resolved", "high")


def test_imports_targets_made_of_stars_do_not_make_lookups_slow():
    """Measured before the limit: each lookup built 19 strings of about 30 KB."""
    import time

    imports = {"#*": {str(i): "*" * 150 for i in range(19)}}
    packages = {"ui": {"imports": imports}}
    context = build_context(["ui/src/a.ts"], packages)
    specifier = "#" + "a" * 199
    start = time.perf_counter()
    for _ in range(5000):
        assert resolve_specifier("ui/src/a.ts", specifier, context).to_path is None
    assert time.perf_counter() - start < 0.5


# --- Declared dependency names, 2026-12-22 -------------------------------------------


def test_dependency_name_longer_than_npm_allows_is_not_kept():
    summary = summarize_package({"dependencies": {"x" * 215: "1", "y" * 214: "1"}, "devDependencies": {"zod": "1"}})
    assert summary is not None
    assert summary.declared == frozenset({"y" * 214, "zod"})
