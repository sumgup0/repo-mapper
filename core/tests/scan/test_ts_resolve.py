"""Where a TypeScript import specifier leads, decided from the scanned file list
and parsed ``package.json`` files alone."""

from __future__ import annotations

import pytest
from repomapper.scan.ts_resolve import (
    PackageSummary,
    resolve_specifier,
    summarize_package,
)

from .ts_resolve_support import _resolve, summarized_context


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
    context = summarized_context(["packages/api/src/a.ts"], _WORKSPACE)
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
    context = summarized_context(["src/a.ts", "lib/index.ts", "lib/src/main.ts"], {"lib": {"types": "src/main.ts"}})
    assert resolve_specifier("src/a.ts", "../lib", context) == (None, "unresolved", "low", "workspace")


@pytest.mark.parametrize("specifier", ["constants/routes", "events/bus", "process/browser", "punycode/", "url/x"])
def test_only_real_builtin_subpaths_are_external(specifier):
    """L2: Node has a fixed list of them; the rest are npm packages or folders."""
    assert _bare(specifier).resolution == "unresolved"


@pytest.mark.parametrize("specifier", ["fs/promises", "path/posix", "util/types", "stream/web", "worker_threads"])
def test_listed_builtin_subpaths_are_external(specifier):
    assert _bare(specifier) == (None, "external", "high", "")


def test_context_keeps_only_what_resolution_needs():
    """M4: a package.json can be megabytes; the context should not hold it."""
    context = summarized_context(
        ["a.ts"], {"": {"name": "a", "scripts": {"x": "y" * 1000}, "dependencies": {"z": "1"}}}
    )
    assert context.packages[""] == PackageSummary(name="a", declared=frozenset({"z"}), imports=None, oversized=False)
    assert "scripts" not in repr(context)


# --- Declared dependency names, 2026-12-22 -------------------------------------------


def test_dependency_name_longer_than_npm_allows_is_not_kept():
    summary = summarize_package({"dependencies": {"x" * 215: "1", "y" * 214: "1"}, "devDependencies": {"zod": "1"}})
    assert summary is not None
    assert summary.declared == frozenset({"y" * 214, "zod"})
