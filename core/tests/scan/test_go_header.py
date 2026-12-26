"""The Go header reader takes untrusted bytes and must stop at the end of the
import section, read every import form Go allows there, and never raise."""

from __future__ import annotations

import time

import pytest
from repomapper.scan.go_header import GoHeader, read_go_header

_ALL_FORMS = (
    b'// import "ghost1"\n/* import "ghost2" */\n//go:build linux\n\npackage main\n\n'
    b'/*\n#include <stdio.h>\n*/\nimport "C"\n\nimport (\n\t"fmt"\n\talias "example.com/m/a"\n'
    b'\t. "example.com/m/b"\n\t_ "example.com/m/c"\n\t`example.com/m/d`\n'
    b'\t"example.com/m/e"; "example.com/m/f"\n)\nimport "os"\n\n'
    b'const s = `import "ghost3"`\nvar t = "import \\"ghost4\\""\n\nfunc main() {}\n'
)
_PATHS = [
    "C",
    "fmt",
    "example.com/m/a",
    "example.com/m/b",
    "example.com/m/c",
    "example.com/m/d",
    "example.com/m/e",
    "example.com/m/f",
    "os",
]


def test_every_import_form_is_read_in_source_order_and_quoted_text_is_not():
    assert read_go_header(_ALL_FORMS) == GoHeader(_PATHS, 0, True)


def test_an_import_after_a_declaration_is_not_an_import():
    source = b'package x\nimport "fmt"\nfunc broken( {\nimport "ghost"\n'
    assert read_go_header(source) == GoHeader(["fmt"], 0, True)


def test_byte_order_mark_and_crlf_change_nothing():
    source = b"\xef\xbb\xbf" + _ALL_FORMS.replace(b"\n", b"\r\n")
    assert read_go_header(source) == GoHeader(_PATHS, 0, True)


@pytest.mark.parametrize("source", [b"", b"\n\n", b"// note\n/* x */\n"])
def test_nothing_but_blank_space_and_comments(source):
    assert read_go_header(source) == GoHeader([], 0, True)


def test_no_package_clause():
    assert read_go_header(b'import "fmt"\n') == GoHeader([], 0, False)


def test_unclosed_group_keeps_what_came_before():
    assert read_go_header(b'package x\nimport (\n"fmt"\n"os') == GoHeader(["fmt"], 0, False)


def test_unclosed_block_comment():
    assert read_go_header(b'package x\nimport "fmt"\n/* never closed') == GoHeader(["fmt"], 0, True)


def test_an_interpreted_string_does_not_cross_a_line():
    assert read_go_header(b'package x\nimport "fm\nt"\n') == GoHeader([], 0, False)


def test_something_that_is_not_a_path_after_import():
    assert read_go_header(b'package x\nimport 42\nimport "os"\n') == GoHeader([], 0, False)


def test_a_backslash_escape_is_counted_not_decoded():
    assert read_go_header(b'package x\nimport "a\\x62c"\nimport "os"\n') == GoHeader(["os"], 1, True)


def test_a_url_with_credentials_is_counted_ae9():
    source = b'package x\nimport "https://user:secret@example.com/x"\n'
    assert read_go_header(source) == GoHeader([], 1, True)


def test_invalid_utf8_in_a_path_is_counted():
    assert read_go_header(b'package x\nimport "a\xff"\n') == GoHeader([], 1, True)


def test_the_same_path_twice_gives_it_twice():
    source = b'package x\nimport a "m/p"\nimport b "m/p"\n'
    assert read_go_header(source) == GoHeader(["m/p", "m/p"], 0, True)


def test_a_semicolon_after_the_import_keyword():
    assert read_go_header(b'package x\nimport ;\nvar "m/p"\n') == GoHeader([], 0, False)


def test_an_alias_that_starts_with_a_digit():
    assert read_go_header(b'package x\nimport 7 "m/p"\n') == GoHeader([], 0, False)


def test_a_package_name_that_starts_with_a_digit():
    assert read_go_header(b'package 9\nimport "fmt"\n') == GoHeader([], 0, False)


def test_a_package_name_of_a_lone_underscore_is_refused_as_go_refuses_it():
    assert read_go_header(b'package _\nimport "fmt"\n') == GoHeader([], 0, False)


def test_an_alias_holding_a_character_that_is_alphanumeric_but_not_a_go_identifier_character_stops_the_read():
    # U+00BD is in category No: str.isalnum() accepts it, Go's identifier rule does not.
    assert read_go_header('package x\nimport a\u00bd "m/p"\n'.encode()) == GoHeader([], 0, False)


def test_an_alias_and_its_path_on_different_lines():
    assert read_go_header(b'package x\nimport a\n"m/p"\n') == GoHeader([], 0, False)


def test_a_keyword_as_an_alias():
    assert read_go_header(b'package x\nimport var "m/p"\n') == GoHeader([], 0, False)


def test_no_semicolon_after_the_package_clause():
    assert read_go_header(b'package x import "fmt"\n') == GoHeader([], 0, False)


def test_two_specs_on_one_line_of_a_group_without_a_semicolon():
    assert read_go_header(b'package x\nimport (\n"a" "b"\n)\n') == GoHeader(["a"], 0, False)


def test_a_comma_after_a_spec_in_a_group_keeps_the_spec():
    assert read_go_header(b'package main\nimport (\n\t"io",\n\t"os"\n)\n') == GoHeader(["io"], 0, False)


def test_a_comma_after_a_single_import_keeps_it():
    assert read_go_header(b'package p\nimport "math" ,\n') == GoHeader(["math"], 0, False)


def test_an_import_with_no_path_stops_the_read():
    assert read_go_header(b'package p\n\nimport ; // x\nimport "fmt"\n') == GoHeader([], 0, False)


def test_a_block_comment_across_lines_is_a_line_break():
    assert read_go_header(b'package x /*\n*/ import "fmt"\n') == GoHeader(["fmt"], 0, True)


def test_everything_on_one_line_with_semicolons():
    assert read_go_header(b'package x; import "fmt"; import "os"\n') == GoHeader(["fmt", "os"], 0, True)


def test_a_line_break_after_the_import_keyword_and_inside_a_group():
    source = b'package x\nimport\n"fmt"\nimport (\n\n"os"\n\n)\n'
    assert read_go_header(source) == GoHeader(["fmt", "os"], 0, True)


def test_a_group_closed_on_the_line_of_its_last_spec():
    assert read_go_header(b'package x\nimport ("fmt"; "os")\n') == GoHeader(["fmt", "os"], 0, True)


def test_the_last_line_has_no_line_feed():
    assert read_go_header(b'package x\nimport "fmt"') == GoHeader(["fmt"], 0, True)


_HOSTILE = {
    "open comments": b"/*" * 1_000_000,
    "quotes": b'"' * 2_000_000,
    "newlines": b"\n" * 2_000_000,
    "unclosed group of paths": b"package p\nimport (" + b'"a"\n' * 400_000,
    "repeated import keyword": b"package p\n" + b"import " * 280_000,
    "unclosed raw string": b"package p\nimport `" + b"a" * 2_000_000,
    "import followed by a long identifier": b"package p\n" + b"import a" * 250_000,
}


@pytest.mark.parametrize("source", list(_HOSTILE.values()), ids=list(_HOSTILE))
def test_hostile_input_returns_a_header_without_raising_in_under_thirty_seconds(source):
    started = time.perf_counter()
    header = read_go_header(source)
    assert isinstance(header, GoHeader)
    # The bound is there to catch growth faster than linear, which on 2 MB
    # would take minutes, not to time the reader. Measured 2026-12-26: the
    # slowest case took 2.35 s on a desktop, about 2.07 s of it inside
    # is_plain_specifier, and CI runners are often 2 to 3 times slower.
    assert time.perf_counter() - started < 30
