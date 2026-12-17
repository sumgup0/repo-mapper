"""Where a TypeScript import specifier leads, decided from the scanned file list
and parsed ``package.json`` files alone."""

from __future__ import annotations

import pytest
from repomapper.scan.ts_resolve import build_context, resolve_specifier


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
