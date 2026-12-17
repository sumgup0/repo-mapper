"""The only code that touches tree-sitter: detecting it and extracting import
specifiers from one file's bytes."""

from __future__ import annotations

import time
from importlib.metadata import PackageNotFoundError

import pytest
from repomapper.scan import ts_accelerator
from repomapper.scan.ts_accelerator import detect_ts_accelerator

_ACCELERATOR, _ = detect_ts_accelerator()
requires_tree_sitter = pytest.mark.skipif(_ACCELERATOR is None, reason="optional tree-sitter packages not installed")


# --- Detection: every interpreter ----------------------------------------------


def _versions(monkeypatch, core="0.27.0", grammar="0.23.2"):
    def version(package):
        found = {"tree-sitter": core, "tree-sitter-typescript": grammar}[package]
        if found is None:
            raise PackageNotFoundError(package)
        return found

    monkeypatch.setattr(ts_accelerator, "version", version)


def _loads(monkeypatch, outcome):
    def load():
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(ts_accelerator, "_load_extractor", load)


@pytest.mark.parametrize("missing", ["core", "grammar"])
def test_missing_package_is_reported_not_raised(monkeypatch, missing):
    _versions(monkeypatch, **{missing: None})
    assert detect_ts_accelerator() == (None, "not installed")


@pytest.mark.parametrize("core", ["0.25.9", "0.28.0", "1.0", "0.9.9"])
def test_untested_tree_sitter_version_is_refused(monkeypatch, core):
    _versions(monkeypatch, core=core)
    assert detect_ts_accelerator() == (None, f"tree-sitter {core} is outside the tested range >=0.26,<0.28")


@pytest.mark.parametrize("grammar", ["0.22.4", "0.24.0"])
def test_untested_grammar_version_is_refused(monkeypatch, grammar):
    _versions(monkeypatch, grammar=grammar)
    expected = f"tree-sitter-typescript {grammar} is outside the tested range >=0.23,<0.24"
    assert detect_ts_accelerator() == (None, expected)


@pytest.mark.parametrize("core", ["", "dev", "x.y", "0"])
def test_version_that_cannot_be_compared_is_refused(monkeypatch, core):
    _versions(monkeypatch, core=core)
    accelerator, reason = detect_ts_accelerator()
    assert accelerator is None
    assert "outside the tested range" in reason


@pytest.mark.parametrize(
    "error", [ImportError("x"), OSError("x"), ValueError("x"), AttributeError("x"), TypeError("x")]
)
def test_package_that_does_not_load_is_reported_not_raised(monkeypatch, error):
    _versions(monkeypatch)
    _loads(monkeypatch, error)
    assert detect_ts_accelerator() == (None, "could not be loaded")


@pytest.mark.parametrize("core", ["0.26.0", "0.26.11", "0.27.0", "0.27.0.post1"])
def test_tested_versions_are_accepted_and_recorded(monkeypatch, core):
    _versions(monkeypatch, core=core)
    _loads(monkeypatch, "extractor")
    accelerator, reason = detect_ts_accelerator()
    assert reason == ""
    assert accelerator is not None
    assert accelerator.extract == "extractor"
    assert accelerator.versions == {"tree_sitter": core, "tree_sitter_typescript": "0.23.2"}


# --- Extraction: only where the packages are installed ---------------------------


def _extract(source, *, is_tsx=False):
    assert _ACCELERATOR is not None
    return _ACCELERATOR.extract(source.encode("utf-8") if isinstance(source, str) else source, is_tsx)


@requires_tree_sitter
@pytest.mark.parametrize("is_tsx", [False, True])
def test_every_import_form_is_extracted_in_order(is_tsx):
    source = """
        import a from "./a";
        import './b';
        export { c } from "./c";
        export * from "./d";
        const e = require("./e");
        const f = await import("./f");
        import type { G } from "./g";
        import h = require("./h");
        const i = import("./i.json", { with: { type: "json" } });
        function late() { return require("./j"); }
    """
    expected = ["./a", "./b", "./c", "./d", "./e", "./f", "./g", "./h", "./i.json", "./j"]
    assert _extract(source, is_tsx=is_tsx) == (expected, 0, False)


@requires_tree_sitter
@pytest.mark.parametrize(
    "source",
    [
        '// import x from "./ghost"',
        '/* require("./ghost") */',
        "const s = 'import y from \"./ghost\"';",
        "import(`./${x}`);",
        "import(`./plain`);",
        "require(x);",
        'require("./a", 1);',
        "require();",
        'other("./a");',
        'foo.require("./a");',
        "export const x = 1;",
        'declare module "./ghost" {}',
        'import("./a" + x);',
    ],
)
def test_text_that_is_not_an_import_gives_nothing(source):
    specifiers, left_out, _has_errors = _extract(source)
    assert (specifiers, left_out) == ([], 0)


@requires_tree_sitter
def test_tsx_grammar_reads_jsx():
    source = 'import a from "./a";\nexport const X = () => <a.B c="import d from \'./no\'">text</a.B>;\nimport "./b";\n'
    assert _extract(source, is_tsx=True) == (["./a", "./b"], 0, False)


@requires_tree_sitter
def test_imports_before_a_syntax_error_are_kept():
    source = 'import "./a";\nimport "./b";\nimport "./c";\nconst = = ;\n'
    assert _extract(source) == (["./a", "./b", "./c"], 0, True)


@requires_tree_sitter
def test_free_text_and_urls_are_left_out_and_counted():
    unusual = ["x" * 201, "a b", "a\\u0007", "a\\nb", "https://user:secret@example.com/x.js", ""]
    source = "".join(f'import "{text}";\n' for text in unusual) + f'import "{"y" * 200}";\n'
    assert _extract(source) == (["y" * 200], len(unusual), False)


@pytest.mark.parametrize(
    "specifier",
    [
        "./a\u202egnp.ts",
        "./a\u200b",
        "./a\u2066b",
        "./a\ufeff",
        "./a\u00a0b",
        "./a\u2028b",
        "./a\ue000",
        "./a\x7f",
        "//user:secret@example.com/x.js",
        "data:text/javascript,alert(1)",
        "DATA:text/javascript,alert(1)",
        "file:///etc/passwd",
        "https:user:secret@example.com/x.js",
        "https:/user:secret@example.com/x.js",
        "javascript:alert(1)",
        "npm:user:secret@example.com",
        "C:/x.ts",
    ],
    ids=[
        "right-to-left override",
        "zero width space",
        "isolate",
        "byte order mark",
        "no-break space",
        "line separator",
        "private use",
        "delete",
        "url without scheme",
        "data url",
        "data url in capitals",
        "file url",
        "url without slashes",
        "url with one slash",
        "script url",
        "second colon",
        "drive letter",
    ],
)
def test_invisible_characters_and_urls_are_not_plain(specifier):
    """They could make one path look like another in the finished guide."""
    assert not ts_accelerator.is_plain_specifier(specifier)


@pytest.mark.parametrize(
    "specifier", ["./a", "@acme/core", "#lib/x.js", "node:fs", "virtual:x", "npm:@a/b@1.2", "./caf\u00e9", "./[id]/(x)"]
)
def test_ordinary_paths_and_names_are_plain(specifier):
    assert ts_accelerator.is_plain_specifier(specifier)


@requires_tree_sitter
def test_specifiers_with_escapes_are_left_out():
    """An escape could hide what rule R20 looks for."""
    assert _extract('import "./\\u0061";\nimport "https:\\u002f/h/x";\n') == ([], 2, False)


@requires_tree_sitter
@pytest.mark.parametrize(
    "source", [b"", b"\xff\xfe\x00", b'\xef\xbb\xbfimport "./a";', b'import "./a";\r\nimport "./b";']
)
def test_unusual_bytes_do_not_raise(source):
    specifiers, _left_out, _has_errors = _extract(source)
    assert specifiers == [name for name in ("./a", "./b") if name.encode() in source]


@requires_tree_sitter
@pytest.mark.parametrize("text", ["(", "`${", "a<", "{", "[", "[a,", "<></"])
def test_malformed_file_at_the_size_limit_is_parsed_or_refused_quickly(text):
    """A tree-sitter query took 31 s on a tenth of this (2026-12-17), and some of
    these need more memory than the worker may use. Either outcome is fine; a
    stall or a dead scan is not."""
    extract = ts_accelerator._load_extractor()
    source = (text.encode() * 2_000_000)[:2_000_000]
    started = time.monotonic()
    try:
        extract(source, text == "<></")
    except ts_accelerator.ExtractionFailed:
        pass
    finally:
        extract.close()
    assert time.monotonic() - started < ts_accelerator._WORKER_SECONDS_PER_FILE + 5


@requires_tree_sitter
def test_files_that_crash_or_flood_the_parser_cost_only_themselves():
    """Inputs found on 2026-12-17: the first overflows tree-sitter's stack on
    Windows, the second needs memory growing with the square of its size (2 GB at
    40 KB). In-process, either ended the scan. A fresh worker, so earlier tests
    cannot have used up its failures."""
    extract = ts_accelerator._load_extractor()
    try:
        outcomes = []
        for source in (b"{a:" * 70_000, b"a<b," * 40_000, b'import "./a";'):
            try:
                outcomes.append(extract(source, False).specifiers)
            except ts_accelerator.ExtractionFailed:
                outcomes.append("failed")
        assert outcomes[1] == "failed"
        assert outcomes[0] in ("failed", [])  # a deeper stack, as on Linux, may parse it
        assert outcomes[2] == ["./a"]
    finally:
        extract.close()
