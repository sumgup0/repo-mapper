"""Path aliases read from scanned ``tsconfig.json`` files (R15)."""

from __future__ import annotations

import pytest
from repomapper.scan import tsconfig
from repomapper.scan.tsconfig import parse_jsonc


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"@/*": ["./src/*"], "b": "*/"}', {"@/*": ["./src/*"], "b": "*/"}),
        ('{"a": 1, // note "x"\n "b": 2}', {"a": 1, "b": 2}),
        ('{/* one\n two */ "a": 1}', {"a": 1}),
        ('{"a": [1, 2, ], }', {"a": [1, 2]}),
        ('{"a": 1, /* last */ }', {"a": 1}),
        ('{"a": ",]", "b": "// no", "c": "\\"/*"}', {"a": ",]", "b": "// no", "c": '"/*'}),
        ('\ufeff{"a": 1}', {"a": 1}),
    ],
    ids=[
        "star in string",
        "line comment",
        "block comment",
        "trailing commas",
        "comma then comment",
        "strings kept",
        "bom",
    ],
)
def test_comments_and_trailing_commas_are_removed_outside_strings_only(text, expected):
    assert parse_jsonc(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "{", '{"a": 1 /* open', '{"a": "open', "[" * 100_000, '{"a": 1,,}'],
    ids=["empty", "open object", "open comment", "open string", "deep nesting", "two commas"],
)
def test_anything_else_malformed_is_a_value_error(text):
    with pytest.raises(ValueError):
        parse_jsonc(text)


@pytest.mark.parametrize("pattern", [tsconfig._COMMENT_RE, tsconfig._TRAILING_COMMA_RE], ids=["comment", "comma"])
@pytest.mark.parametrize(
    "tail", ["", "x", "\\", '\\"', "\\\\"], ids=["nothing", "text", "backslash", "escaped quote", "two"]
)
def test_an_unclosed_string_is_matched_to_the_end(pattern, tail):
    """If it were not, the search would start over at every quote inside it: 256 KB
    took minutes when the string ended in a lone backslash (2026-12-21)."""
    text = '"' + '\\"' * 3 + tail
    assert pattern.match(text).end() == len(text)
