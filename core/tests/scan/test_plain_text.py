"""The gate for text a scanned repository chooses before it enters repo-map.json.

Fake credentials are joined from pieces at run time so that secret scanners
watching this repository do not report the tests themselves.
"""

from __future__ import annotations

from typing import Any

import pytest
from repomapper.scan import secrets
from repomapper.scan.plain_text import MAX_TEXT_LENGTH, is_plain_label, redacted_text

_FAKE_TOKEN = "ghs" + "_" + "a1B2" * 9


@pytest.mark.parametrize(
    "label",
    ["react", "@scope/pkg", "github.com/a/b/v2", "org.apache:commons-lang3", "test:unit:watch", "left-pad"],
)
def test_ordinary_dependency_and_script_names_are_plain_labels(label: str) -> None:
    assert is_plain_label(label)


@pytest.mark.parametrize(
    "label",
    [
        "",
        "a" * 201,
        "has space",
        "bell\x07char",
        "blank\u3164letter",
        "https://example.com/x",
        "a//b",
        3,
        None,
        _FAKE_TOKEN,
    ],
    ids=[
        "empty",
        "201-chars",
        "space",
        "control-character",
        "invisible-letter",
        "url",
        "double-slash",
        "int",
        "none",
        "fake-credential",
    ],
)
def test_text_that_is_not_a_plain_name_is_refused_as_a_label(label: Any) -> None:
    assert not is_plain_label(label)


def test_a_label_of_exactly_200_characters_is_accepted() -> None:
    assert is_plain_label("a" * 200)


def test_a_clean_command_line_is_returned_unchanged() -> None:
    command = "vitest run --coverage && tsc -p tsconfig.json"
    assert redacted_text(command) == command


def test_an_empty_command_line_is_returned_as_empty_text() -> None:
    assert redacted_text("") == ""


def test_a_command_line_holding_a_recognized_credential_comes_back_redacted() -> None:
    result = redacted_text(f"curl -H 'Authorization: token {_FAKE_TOKEN}' https://api.example.com")

    assert result is not None
    assert _FAKE_TOKEN not in result
    assert result == secrets.redact(f"curl -H 'Authorization: token {_FAKE_TOKEN}' https://api.example.com")[0]


@pytest.mark.parametrize(
    "text",
    [3, None, ["vite"], {"a": "b"}, "a" * (MAX_TEXT_LENGTH + 1), "line one\nline two", "abc\u202edef", "x\u3164y"],
    ids=["int", "none", "list", "dict", "2001-chars", "newline", "rtl-override", "invisible-letter"],
)
def test_free_text_that_is_not_a_printable_bounded_string_is_refused(text: Any) -> None:
    assert redacted_text(text) is None


def test_free_text_at_the_length_limit_is_accepted() -> None:
    assert redacted_text("a" * MAX_TEXT_LENGTH) == "a" * MAX_TEXT_LENGTH


def test_a_custom_length_limit_is_honoured() -> None:
    assert redacted_text("abcdef", max_length=5) is None
    assert redacted_text("abcde", max_length=5) == "abcde"


@pytest.mark.parametrize(
    "label",
    ["https:user:password@host", "user:password@registry.example", "token:x-oauth-basic@github.com"],
)
def test_a_label_shaped_like_credentials_before_a_host_is_refused(label: str) -> None:
    # A URL can be written without its slashes, so "//" alone does not keep
    # "name:secret@host" out.
    assert not is_plain_label(label)


@pytest.mark.parametrize(
    "label", ["@scope/pkg", "org.apache:commons-lang3", "test:unit:watch", "git@github.com:org/repo"]
)
def test_colons_and_at_signs_that_carry_no_secret_are_still_plain_labels(label: str) -> None:
    assert is_plain_label(label)
