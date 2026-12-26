"""Read the import paths of one Go file from its header, with the standard
library only.

A hand-written reader is allowed here, and not for TypeScript, because Go's
grammar puts every import declaration between the package clause and the first
other declaration, and nothing else may stand there but comments. The reader
therefore never has to guess what is code: it reads a short, closed grammar and
stops at the first token that is not ``import``. TypeScript imports can follow
any statement, and finding them means telling strings, template literals,
regular expressions and JSX apart, which only a real parser does. The owner's
ruling is Q2 in docs/brainstorms/2026-12-26-go-import-edges-requirements.md.

The grammar read, and nothing more::

    file    = [BOM] skip "package" skip identifier { skip import } skip rest
    import  = "import" skip ( spec | "(" { skip spec } skip ")" )
    spec    = [ identifier | "." ] skip string
    string  = '"' ... '"' on one line, a backslash skips the next character
            | "`" ... "`"
    skip    = spaces, tabs, CR, LF, ";", "//" to end of line, "/*" to "*/"

The source is untrusted, so the read is one forward pass that jumps to the end
of a comment or string with ``str.find``: no recursion, and no regular
expression over the whole text.
"""

from __future__ import annotations

from typing import NamedTuple

from .plain_text import is_plain_specifier

_BLANK = frozenset(" \t\r\n;")


class GoHeader(NamedTuple):
    specifiers: list[str]  # plain import paths, in source order
    left_out: int  # import specs not recorded (G4)
    complete: bool  # False when the import section could not be read to its end


def _skip(text: str, i: int) -> int:
    """Return the position of the next token at or after ``i``, or ``len(text)``.
    A block comment that is never closed runs to the end of the input."""
    n = len(text)
    while i < n:
        if text[i] in _BLANK:
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i + 2)
            i = n if end < 0 else end + 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            break
    return i


def _identifier_end(text: str, i: int) -> int:
    n = len(text)
    while i < n and (text[i].isalnum() or text[i] == "_"):
        i += 1
    return i


def _string(text: str, i: int) -> tuple[str, bool, int] | None:
    """Read the string that starts at ``i``: its contents, whether it holds a
    backslash, and the position after it. None when there is no complete string
    at ``i``."""
    if text.startswith("`", i):
        end = text.find("`", i + 1)
        if end < 0:
            return None
        value = text[i + 1 : end]
        return value, "\\" in value, end + 1
    if not text.startswith('"', i):
        return None
    # The closing quote only ever moves forward, and each backslash moves the
    # search start past the character it escapes, so the whole string is
    # scanned a bounded number of times however many escapes it holds.
    start = i + 1
    close = text.find('"', start)
    j = start
    has_backslash = False
    while close >= 0:
        backslash = text.find("\\", j, close)
        if backslash < 0:
            break
        has_backslash = True
        j = backslash + 2
        if j > close:
            close = text.find('"', j)
    if close < 0 or text.find("\n", start, close) >= 0:
        return None
    return text[start:close], has_backslash, close + 1


def read_go_header(source: bytes) -> GoHeader:
    """Return the import paths of one Go file, read from its header."""
    text = source.decode("utf-8", "replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    n = len(text)
    specifiers: list[str] = []
    left_out = 0

    i = _skip(text, 0)
    if i >= n:
        return GoHeader([], 0, True)
    end = _identifier_end(text, i)
    if text[i:end] != "package":
        return GoHeader([], 0, False)
    i = _skip(text, end)
    end = _identifier_end(text, i)
    if end == i:
        return GoHeader([], 0, False)
    i = end

    while True:
        i = _skip(text, i)
        end = _identifier_end(text, i)
        if text[i:end] != "import":
            return GoHeader(specifiers, left_out, True)
        i = _skip(text, end)
        grouped = text.startswith("(", i)
        if grouped:
            i += 1
        while True:
            if grouped:
                i = _skip(text, i)
                if i >= n:
                    return GoHeader(specifiers, left_out, False)
                if text[i] == ")":
                    i += 1
                    break
            # An optional package name or "." before the path.
            i = i + 1 if text.startswith(".", i) else _identifier_end(text, i)
            i = _skip(text, i)
            read = _string(text, i)
            if read is None:
                return GoHeader(specifiers, left_out, False)
            value, has_backslash, i = read
            # A path with an escape is counted, not decoded: decoding would let
            # an escape spell text the plain-text predicate is meant to keep out.
            if not has_backslash and is_plain_specifier(value):
                specifiers.append(value)
            else:
                left_out += 1
            if not grouped:
                break
