"""The one safe way to read ``package.json`` from a scanned repository."""

from __future__ import annotations

import pytest
from repomapper.scan import npm
from repomapper.scan.assemble import build_detail


def test_nested_json_does_not_end_the_scan(tmp_path):
    (tmp_path / "package.json").write_text("[" * 100_000, encoding="utf-8")
    (tmp_path / "a.py").write_text("import os\n", encoding="utf-8")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert detail["manifests"][0]["warnings"] == ["package.json: could not be parsed as JSON"]
    assert [edge["raw_specifier"] for edge in detail["import_edges"]] == ["os"]


@pytest.mark.parametrize(
    "text",
    ["[" * 100_000, '{"a":' * 100_000, "{", "[]", '"text"', "9" * 5000, ""],
    ids=["nested arrays", "nested objects", "cut short", "array", "string", "huge integer", "empty"],
)
def test_text_that_is_not_a_json_object_is_refused(text):
    assert npm.parse_package_json(text) is None


def test_byte_order_mark_is_accepted():
    assert npm.parse_package_json('\ufeff{"name": "a"}') == {"name": "a"}


def test_file_over_the_read_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(npm, "MAX_READ_BYTES", 10)
    (tmp_path / "fits.json").write_text('{"a": 100}', encoding="utf-8")
    (tmp_path / "over.json").write_text('{"a": 1000}', encoding="utf-8")
    assert npm.read_package_json(tmp_path, "fits.json") == {"a": 100}
    assert npm.read_package_json(tmp_path, "over.json") is None
    # Cut at the limit, this one would still be a valid object.
    (tmp_path / "padded.json").write_text('{"a": 1}' + " " * 4, encoding="utf-8")
    assert npm.read_package_json(tmp_path, "padded.json") is None


def test_missing_or_binary_file_is_refused(tmp_path):
    (tmp_path / "package.json").write_bytes(b'{"a": "\x00"}')
    assert npm.read_package_json(tmp_path, "package.json") is None
    assert npm.read_package_json(tmp_path, "gone/package.json") is None


def test_text_over_the_read_limit_is_refused_even_when_valid(monkeypatch):
    monkeypatch.setattr(npm, "MAX_READ_BYTES", 10)
    assert npm.parse_package_json('{"a": 100}') == {"a": 100}
    assert npm.parse_package_json('{"a": 1000}') is None
