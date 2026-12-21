"""The only code that touches tree-sitter: detecting it and extracting import
specifiers from one file's bytes."""

from __future__ import annotations

import os
import sys
import time
from importlib.metadata import PackageNotFoundError

import pytest
from repomapper.scan import ts_accelerator
from repomapper.scan.ts_accelerator import detect_ts_accelerator

_ACCELERATOR, _WHY_NOT = detect_ts_accelerator()
# M6: CI legs that install the parser set this, so that a broken accelerator
# fails there instead of skipping every test that needs it.
if _ACCELERATOR is None and os.environ.get("REPO_MAPPER_REQUIRE_ACCELERATOR"):
    raise RuntimeError(f"REPO_MAPPER_REQUIRE_ACCELERATOR is set, but the accelerator is unavailable: {_WHY_NOT}")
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
    assert _extract(source, is_tsx=is_tsx)[:3] == (expected, 0, False)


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
    specifiers, left_out, _has_errors = _extract(source)[:3]
    assert (specifiers, left_out) == ([], 0)


@requires_tree_sitter
def test_tsx_grammar_reads_jsx():
    source = 'import a from "./a";\nexport const X = () => <a.B c="import d from \'./no\'">text</a.B>;\nimport "./b";\n'
    assert _extract(source, is_tsx=True)[:3] == (["./a", "./b"], 0, False)


@requires_tree_sitter
def test_imports_before_a_syntax_error_are_kept():
    source = 'import "./a";\nimport "./b";\nimport "./c";\nconst = = ;\n'
    assert _extract(source)[:3] == (["./a", "./b", "./c"], 0, True)


@requires_tree_sitter
def test_free_text_and_urls_are_left_out_and_counted():
    unusual = ["x" * 201, "a b", "a\\u0007", "a\\nb", "https://user:secret@example.com/x.js", ""]
    source = "".join(f'import "{text}";\n' for text in unusual) + f'import "{"y" * 200}";\n'
    assert _extract(source)[:3] == (["y" * 200], len(unusual), False)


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
    assert _extract('import "./\\u0061";\nimport "https:\\u002f/h/x";\n')[:3] == ([], 2, False)


@requires_tree_sitter
@pytest.mark.parametrize(
    "source", [b"", b"\xff\xfe\x00", b'\xef\xbb\xbfimport "./a";', b'import "./a";\r\nimport "./b";']
)
def test_unusual_bytes_do_not_raise(source):
    specifiers, _left_out, _has_errors = _extract(source)[:3]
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


# --- Review findings, 2026-12-17 -------------------------------------------------


@pytest.mark.parametrize(
    "outcome",
    [None, UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), OSError("gone")],
    ids=["metadata without a version", "unreadable metadata", "half removed"],
)
def test_broken_install_is_reported_not_raised(monkeypatch, outcome):
    """M1: a scan of any repository used to end with a traceback."""

    def version(package):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(ts_accelerator, "version", version)
    assert detect_ts_accelerator() == (None, "not installed")


@pytest.mark.parametrize(
    "specifier",
    [
        "./x.js?key=AKIAIOSFODNN7EXAMPLE",
        "cdn.example.com/x.js?t=ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "//cdn.example.com/x.js",
        "./a\u3164b",
        "./a\u115f",
        "./a\uffa0",
        "./a\u2800",
        "./a\ufe0f",
        "./a\U000e0101",
        "./a\ufffd",
        "./cafe\u0301",
        "<img/src=x/onerror=alert(1)>",
        "./a'b",
        './a"b',
        "./a`b",
    ],
    ids=[
        "aws key",
        "github token",
        "protocol-relative",
        "hangul filler",
        "choseong filler",
        "halfwidth filler",
        "braille blank",
        "variation selector",
        "variation selector supplement",
        "replacement character",
        "combining accent",
        "html",
        "apostrophe",
        "quote",
        "backtick",
    ],
)
def test_secrets_invisible_letters_and_markup_are_not_plain(specifier):
    """M2, L4: none of these may reach the map."""
    assert not ts_accelerator.is_plain_specifier(specifier)


@pytest.mark.parametrize("scheme", ["astro", "bun", "cloudflare", "deno", "jsr", "node", "npm", "virtual"])
def test_every_known_module_prefix_is_plain(scheme):
    assert ts_accelerator.is_plain_specifier(f"{scheme}:x")


@pytest.mark.parametrize(
    "specifier", ["./[id]/page", "./(group)/x", "./a?raw", "@scope/pkg", "./\u00e9t\u00e9", "./\u65e5\u672c"]
)
def test_paths_people_write_stay_plain(specifier):
    assert ts_accelerator.is_plain_specifier(specifier)


@requires_tree_sitter
@pytest.mark.parametrize(
    "source",
    ['import { x } from "./b1\n;\n', 'import "./ab', "import './ab\n", 'export * from "./ab\n'],
    ids=["unclosed before newline", "cut at end of file", "single quote", "export"],
)
def test_string_that_was_never_closed_gives_no_specifier(source):
    """M5: the parser closes it with an invisible quote, and cutting the quotes off
    then removed the last real character, turning ./b1 into ./b."""
    assert _extract(source).specifiers == []


@requires_tree_sitter
@pytest.mark.parametrize("source", ['import(/* c */ "./a")', 'import(\n  // c\n  "./a")'])
def test_comment_before_a_dynamic_import_argument_is_skipped(source):
    assert _extract(source).specifiers == ["./a"]


@requires_tree_sitter
def test_dynamic_import_without_arguments_gives_nothing():
    assert _extract("import();").specifiers == []


# --- Third review, 2026-12-17 ------------------------------------------------------


@requires_tree_sitter
def test_each_file_is_freed_before_the_next_is_parsed():
    """M1: a valid 500 KB file fit a 200 MB worker alone, but failed every
    second time while the previous file's tree was still held (2026-12-17)."""
    extract = ts_accelerator.WorkerExtractor(
        [sys.executable, str(ts_accelerator._WORKER_SCRIPT)],
        memory_bytes=200 * 1024 * 1024,
        seconds_per_file=30,
        max_failures=9,
        seconds_total=600,
    )
    source = b"a(b,c,d,e,f,g,h,i,j,k,l,m,n,o,p,q,r,s,t,u,v,w,x,y,z);\n" * 9000
    try:
        for _ in range(3):
            extract(source, False)
    finally:
        extract.close()


@requires_tree_sitter
@pytest.mark.parametrize(
    "source",
    [
        'const s = `abc\nimport x from "./ghost";\n',
        'import "./a";\nconst = = ;\nimport "./ghost";\n',
        'import "./a";\nfunction f( {\nimport "./ghost";\n',
    ],
    ids=["unclosed template", "statement error", "unclosed brace"],
)
def test_nothing_after_the_first_parse_error_is_trusted(source):
    """L2: recovery after an error can read text as an import that is not one."""
    found = _extract(source)
    assert "./ghost" not in found.specifiers
    assert found.has_errors is True
    assert found.specifiers == (["./a"] if source.startswith("import") else [])


def test_startup_check_failure_means_no_accelerator(monkeypatch, tmp_path):
    """L8: the probe parse at startup is what turns a broken install into a
    reason instead of a failure on every file."""
    broken = tmp_path / "worker.py"
    broken.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    _versions(monkeypatch)
    monkeypatch.setattr(ts_accelerator, "_WORKER_SCRIPT", broken)
    assert detect_ts_accelerator() == (None, "could not be loaded")


# --- Exported names (schema 1.3): the same parse also records what a file exports ---


@requires_tree_sitter
@pytest.mark.parametrize("is_tsx", [False, True])
def test_every_covered_export_form_records_its_name(is_tsx):
    source = """
        export function f() {}
        export async function af() {}
        export function* g() {}
        export class C {}
        export abstract class AC {}
        export interface I {}
        export type T = string;
        export enum E { A }
        export const enum CE { B }
        export namespace N {}
        export const k = 1, k2 = 2;
        export let l;
        export var v = 3;
        export declare function df(): void;
        export declare const dc: number;
        export declare class DC {}
        const local = 1, other = 2, third = 3;
        export { local, other as renamed };
        export type { third };
        export default function named() {}
    """
    found = _extract(source, is_tsx=is_tsx)
    assert list(found.exports) == [
        "f", "af", "g", "C", "AC", "I", "T", "E", "CE", "N", "k", "k2", "l", "v",
        "df", "dc", "DC", "local", "renamed", "third", "named",
    ]  # fmt: skip
    assert found.exports_left_out == 0


@requires_tree_sitter
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("export default class Widget {}", ["Widget"]),
        ("export default abstract class Base {}", ["Base"]),
        ("export default interface Shape {}", ["Shape"]),
        ("const app = 1;\nexport default app;", ["app"]),
        ("const a = 1;\nexport { a as default };", ["a"]),
    ],
)
def test_a_named_default_export_records_the_name(source, expected):
    assert list(_extract(source).exports) == expected


@requires_tree_sitter
@pytest.mark.parametrize(
    "source",
    [
        'export { a } from "./a";',
        'export * from "./b";',
        'export * as ns from "./c";',
        "export default function () {}",
        "export default class {}",
        "export default (1 + 2);",
        'declare module "m" { export const inner = 1; }',
        "declare global { export const g: number; }",
        "export namespace N { export const nested = 1; }",
        "class Hidden { method() {} }\nconst notExported = 1;",
        "export class Owner { method() {} field = 1; }",
    ],
    ids=[
        "re-export",
        "export star",
        "export star as",
        "anonymous default function",
        "anonymous default class",
        "default expression",
        "module augmentation",
        "global augmentation",
        "namespace member",
        "not exported",
        "class members",
    ],
)
def test_forms_outside_the_index_record_nothing_beyond_top_level_names(source):
    """Documented as left out, without a warning: nothing at the top level is lost."""
    found = _extract(source)
    assert [name for name in found.exports if name not in ("N", "Owner")] == []
    assert found.exports_left_out == 0


@requires_tree_sitter
@pytest.mark.parametrize(
    ("source", "left_out"),
    [
        ("export const { a, b } = o;", 1),
        ("export const [x] = arr, plain = 1;", 1),
        ("export = thing;", 1),
        ("export import A = B.C;", 1),
        ("export namespace A.B {}", 1),
        ("export declare namespace A.B.C {}", 1),
        ('export declare module "x" {}', 0),
        ('const c = 1;\nexport { c as "quoted" };', 1),
        ('export { "quoted" as q } from "./x";', 0),
    ],
)
def test_exports_whose_name_cannot_be_recorded_are_counted(source, left_out):
    found = _extract(source)
    assert found.exports_left_out == left_out
    assert list(found.exports) == (["plain"] if "plain" in source else [])


@requires_tree_sitter
def test_export_names_with_escapes_are_left_out():
    """An escaped identifier could spell a name that is not what the source shows."""
    found = _extract("export const \\u0061bc = 1;\nexport const ok = 2;\n")
    assert list(found.exports) == ["ok"]
    assert found.exports_left_out == 1


@requires_tree_sitter
def test_no_exported_name_after_the_first_parse_error_is_trusted():
    found = _extract("export const before = 1;\nconst = = ;\nexport const after = 2;\n")
    assert found.has_errors is True
    assert list(found.exports) == ["before"]


@pytest.mark.parametrize("name", ["a", "_private", "$store", "GenericParser", "caf\u00e9", "x" * 200, "k2"])
def test_identifier_names_are_plain(name):
    assert ts_accelerator.is_plain_name(name)


@pytest.mark.parametrize(
    "name",
    ["", "x" * 201, "2fast", "a b", "a-b", "a.b", "\\u0061", "a\u200bb", "a\u3164", "AKIAIOSFODNN7EXAMPLE", 3, None],
)
def test_other_names_are_not_plain(name):
    assert not ts_accelerator.is_plain_name(name)
