"""Where a TypeScript import leads through tsconfig path aliases, and imports written in JavaScript files."""

from __future__ import annotations

import pytest
from repomapper.scan.ts_resolve import (
    AliasTable,
    build_context,
    governing_config,
    resolve_specifier,
    script_context,
)

from .ts_resolve_support import _CORE_BUILD, summarized_context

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
    context = summarized_context([from_path, *files], _ALIASED_WORKSPACE, tables)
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
    context = summarized_context(
        ["ui/a.ts", *files], core, {"ui": _table({"@acme/core/*": ["../core/src/*", "../core/*"]})}
    )
    assert resolve_specifier("ui/a.ts", specifier, context) == _ALIAS


@pytest.mark.parametrize("beside", ["ui/a/x.js", "ui/a/x.jsx", "ui/a/x.tsx"])
@pytest.mark.parametrize(("specifier", "targets"), [("@/x.ts", ["./a/*", "./b/*"]), ("@/x", ["./a/x.ts", "./b/*.ts"])])
def test_missing_ts_file_beside_another_of_its_name_hides_the_later_targets(beside, specifier, targets):
    """TypeScript reads x.ts as x with any extension once x.ts is not there."""
    assert _aliased(specifier, [beside, "ui/b/x.ts"], {"@/*": targets}) == _ALIAS


def test_javascript_file_an_alias_leads_to_hides_the_package_file():
    core = {"ui": {}, "core": {"name": "@acme/core"}}
    files = ["ui/a.ts", "core/src/auth.js", "core/auth.ts"]
    context = summarized_context(files, core, {"ui": _table({"@acme/core/*": ["../core/src/*"]})})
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
    context = summarized_context(["ui/a.ts", *files], packages, {"ui": _table({"@acme/core": ["../core"]})})
    assert resolve_specifier("ui/a.ts", "@acme/core", context) == expected


@pytest.mark.parametrize("extra", [{}, {"exports": {".": {"import": "./dist/index.js"}}}], ids=["main", "exports too"])
def test_alias_to_the_directory_of_a_built_package_leads_to_its_source(extra):
    packages = {"ui": {}, "packages/core": {"name": "@acme/core", "main": "./dist/index.js", **extra}}
    tables = {"ui": _table({"@acme/core": ["../packages/core"]}), "packages/core": _CORE_BUILD}
    context = summarized_context(["ui/a.ts", "packages/core/src/index.ts"], packages, tables)
    found = resolve_specifier("ui/a.ts", "@acme/core", context)
    assert found == ("packages/core/src/index.ts", "resolved", "low", "")


def test_alias_to_a_missing_ts_file_beside_its_declaration_is_not_the_package_entry():
    files = ["core/src/main.ts", "core/src/index.d.ts"]
    packages = {"ui": {}, "core": {"name": "@acme/core", "main": "./src/main.ts"}}
    table = _table({"@acme/core": ["../core/src/index.ts"]})
    context = summarized_context(["ui/a.ts", *files], packages, {"ui": table})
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
        context = summarized_context(files, packages, {"ui": _table({"@acme/core/*": targets})})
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
    without = tuple(
        resolve_specifier("ui/src/a.ts", specifier, summarized_context(["ui/src/a.ts"], _ALIASED_WORKSPACE))
    )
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
    context = script_context(summarized_context([from_path, *files], packages or {}, aliases))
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
