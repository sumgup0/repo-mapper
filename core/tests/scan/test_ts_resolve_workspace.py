"""Where a TypeScript import of a workspace package's own name leads."""

from __future__ import annotations

import pytest
from repomapper.scan.ts_resolve import AliasTable, build_context, resolve_specifier

from .ts_resolve_support import _CORE_BUILD, summarized_context

# --- R14: a workspace package's own name leads to its entry file -------------
#
# Approved 2026-12-18 after a trial on a TypeScript workspace monorepo left 307
# imports of the workspace's own packages unresolved, so its guide had almost
# no cross-package graph.


def _workspace(specifier, manifest, files, *, directory="packages/core", extra=None):
    packages = {directory: {"name": "@acme/core", **manifest}, **(extra or {})}
    context = summarized_context(["apps/web/a.ts", *files], packages)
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


def _built(manifest, files, *, specifier="@acme/core", tables=None):
    """Import the package from another one; ``files`` are inside the package."""
    packages = {"packages/core": {"name": "@acme/core", **manifest}}
    scanned = ["apps/web/a.ts", *(f"packages/core/{path}" for path in files)]
    tables = {"packages/core": _CORE_BUILD} if tables is None else tables
    to_path, resolution, confidence, reason = resolve_specifier(
        "apps/web/a.ts", specifier, summarized_context(scanned, packages, tables)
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
    context = summarized_context(["a.ts", "src/index.ts"], {"": {"name": "app", "main": "./index.js"}}, {"": table})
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
    context = summarized_context(["a.ts", "core/sub/index.ts", "core/sub/lib.ts"], packages)
    assert resolve_specifier("a.ts", "@acme/core/sub", context) == _NOT_FOUND


def test_subpath_of_a_name_two_packages_share_is_not_resolved():
    context = summarized_context(["a.ts", "x/b.ts", "y/b.ts"], {"x": {"name": "core"}, "y": {"name": "core"}})
    assert resolve_specifier("a.ts", "core/b", context) == _NOT_FOUND


@pytest.mark.parametrize("files", [["n.ts", "b.ts"], ["b.ts"], []], ids=["two files", "one file", "none"])
def test_imports_entry_with_unlike_workspace_targets_is_a_limit_and_not_a_finding(files):
    packages = {
        "ui": {"imports": {"#x": {"node": "@acme/core/n", "default": "@acme/core/b"}}},
        "core": {"name": "@acme/core"},
    }
    context = summarized_context(["ui/a.ts", *(f"core/{path}" for path in files)], packages)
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
