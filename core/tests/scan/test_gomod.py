from __future__ import annotations

from pathlib import Path

from repomapper.scan.fsutil import MAX_READ_BYTES
from repomapper.scan.gomod import GoMod, parse_go_mod, read_go_mod


def test_module_and_requires_in_single_and_block_form():
    text = (
        "module example.com/m // the module\n\ngo 1.27\n\n"
        "require (\n\tgithub.com/foo/bar v1.2.3\n\tgithub.com/baz/qux v0.0.1 // indirect\n)\n\n"
        "require github.com/single/dep v1.0.0\n"
        "replace github.com/foo/bar => ../bar\n"
        "exclude (\n\tgithub.com/ex/cluded v1.0.0\n)\n"
    )
    assert parse_go_mod(text) == GoMod(
        "example.com/m", ("github.com/baz/qux", "github.com/foo/bar", "github.com/single/dep")
    )


def test_a_double_quoted_module_path_is_read_without_its_quotes():
    assert parse_go_mod('module "example.com/m"\n').module == "example.com/m"


def test_a_raw_quoted_module_path_is_read_without_its_backticks():
    assert parse_go_mod("module `example.com/m`\n").module == "example.com/m"


def test_a_module_path_in_block_form_is_read_from_the_first_line_of_the_block():
    assert parse_go_mod("module (\n\texample.com/m\n)\n").module == "example.com/m"


def test_a_file_without_a_module_line_has_no_module_and_no_requires():
    assert parse_go_mod("go 1.27\n") == GoMod(None, ())


def test_a_module_path_that_is_not_a_plain_specifier_is_dropped():
    assert parse_go_mod("module https://user:pw@example.com/m\n").module is None


def test_a_module_path_that_is_not_plain_and_holds_no_comment_marker_is_dropped_by_the_plainness_check():
    # No "//" in the path, so the comment cut leaves it whole and the plainness check alone must drop it.
    assert parse_go_mod("module example.com/<m>\n").module is None


def test_a_quoted_require_path_is_read_without_its_quotes():
    assert parse_go_mod('require "example.com/x" v1.0.0\n').requires == ("example.com/x",)


def test_a_byte_order_mark_before_the_module_line_is_ignored():
    assert parse_go_mod("\ufeffmodule example.com/m\n").module == "example.com/m"


def test_lines_in_a_replace_block_are_not_requires():
    assert parse_go_mod("replace (\n\ta.example/x v1 => b.example/y v2\n)\n").requires == ()


def test_read_go_mod_gives_none_for_a_binary_a_missing_or_an_oversized_file(tmp_path: Path):
    (tmp_path / "binary.mod").write_bytes(b"module example.com/m\n\x00\x01")
    (tmp_path / "big.mod").write_bytes(b"module example.com/m\n" + b"/" * (MAX_READ_BYTES + 1 - 21))
    assert (tmp_path / "big.mod").stat().st_size == MAX_READ_BYTES + 1

    assert read_go_mod(tmp_path, "binary.mod") is None
    assert read_go_mod(tmp_path, "missing.mod") is None
    assert read_go_mod(tmp_path, "big.mod") is None


def test_read_go_mod_parses_a_file_that_starts_with_a_byte_order_mark(tmp_path: Path):
    (tmp_path / "go.mod").write_bytes("\ufeffmodule example.com/m\nrequire a.example/x v1.0.0\n".encode())
    assert read_go_mod(tmp_path, "go.mod") == GoMod("example.com/m", ("a.example/x",))
