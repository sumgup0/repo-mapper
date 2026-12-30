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

The grammar is Go's own for the header, so that only an import Go would accept
is counted and nothing is taken after the first syntax error (G3)::

    file  = "package" pkg ";" { "import" decl ";" } rest
    decl  = spec | "(" { spec ";" } ")"       the ";" before ")" may be left out
    spec  = [ name | "." ] string
    name  = an identifier that is not a Go keyword ("_" is a name)
    pkg   = a name other than "_"

Tokens, after a leading byte order mark is dropped:

- Blank: space, tab, CR, and a ``/* */`` comment with no line feed in it.
- Line break: a line feed, and a ``/* */`` comment that holds one. A ``//``
  comment runs up to its line feed. An unclosed ``/*`` runs to the end.
- An identifier (``_`` or a letter, then ``_``, letters and digits, where a
  letter is a Unicode letter and a digit a Unicode decimal digit, category Nd,
  as in Go), a string (``"..."`` on one line, a backslash skips the next
  character, or a raw string between backticks), ``(``, ``)``, ``.`` and ``;``.
  Anything else is unexpected.
- As in the Go specification, a line break or the end of input after an
  identifier that is not a keyword, a string or ``)`` produces a ``;``. After a
  keyword such as ``import`` it does not, which is why ``import`` may end a line.

The source is untrusted, so the read is one forward pass that jumps to the end
of a comment or string with ``str.find``: no recursion, and no regular
expression over the whole text.
"""

from __future__ import annotations

from typing import NamedTuple

from .plain_text import is_plain_specifier

# Go's 25 keywords.
_KEYWORDS = frozenset(
    {
        "break",
        "case",
        "chan",
        "const",
        "continue",
        "default",
        "defer",
        "else",
        "fallthrough",
        "for",
        "func",
        "go",
        "goto",
        "if",
        "import",
        "interface",
        "map",
        "package",
        "range",
        "return",
        "select",
        "struct",
        "switch",
        "type",
        "var",
    }
)

# Token kinds.
_IDENT = "identifier"
_STRING = "string"
_SEMI = ";"
_END = "end"
_UNEXPECTED = "unexpected"
_PUNCTUATION = frozenset("().;")


class _Token(NamedTuple):
    """One token of the header."""

    kind: str
    # The identifier or the string's contents.
    text: str
    # Only ever True for a string.
    has_backslash: bool


class GoHeader(NamedTuple):
    specifiers: list[str]  # plain import paths, in source order
    left_out: int  # import specs not recorded (G4)
    complete: bool  # False when the import section could not be read to its end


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


class _Lexer:
    """Go's tokens for the header, with automatic semicolons. After an
    unexpected token the reader stops, so the lexer need not recover."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0
        # Whether a line break or the end of input now produces a ";".
        self.semicolon_due = False

    def _automatic_semicolon(self) -> _Token | None:
        if self.semicolon_due:
            self.semicolon_due = False
            return _Token(_SEMI, ";", False)
        return None

    def next(self) -> _Token:
        text, n = self.text, len(self.text)
        while True:
            i = self.i
            if i >= n:
                return self._automatic_semicolon() or _Token(_END, "", False)
            c = text[i]
            if c in " \t\r":
                self.i = i + 1
            elif c == "\n":
                self.i = i + 1
                token = self._automatic_semicolon()
                if token:
                    return token
            elif text.startswith("//", i):
                end = text.find("\n", i + 2)
                self.i = n if end < 0 else end
            elif text.startswith("/*", i):
                end = text.find("*/", i + 2)
                if end < 0:
                    self.i = n
                    continue
                self.i = end + 2
                if text.find("\n", i + 2, end) >= 0:
                    token = self._automatic_semicolon()
                    if token:
                        return token
            elif c == "_" or c.isalpha():
                end = i + 1
                # Go's letters are Unicode letters and "_", its digits only
                # category Nd: str.isalnum() would also take signs such as U+00BD.
                while end < n and (text[end] == "_" or text[end].isalpha() or text[end].isdecimal()):
                    end += 1
                self.i = end
                word = text[i:end]
                self.semicolon_due = word not in _KEYWORDS
                return _Token(_IDENT, word, False)
            elif c in '"`':
                read = _string(text, i)
                if read is None:
                    return _Token(_UNEXPECTED, c, False)
                value, has_backslash, self.i = read
                self.semicolon_due = True
                return _Token(_STRING, value, has_backslash)
            elif c in _PUNCTUATION:
                self.i = i + 1
                self.semicolon_due = c == ")"
                return _Token(c, c, False)
            else:
                return _Token(_UNEXPECTED, c, False)


def _is_name(token: _Token) -> bool:
    return token.kind == _IDENT and token.text not in _KEYWORDS


# Compared with tree-sitter-go 0.25.0 (tree-sitter 0.27.0) over the 12,453 .go
# files of golang/go at 9affd0ffedd8 (2026-12-26). 3 are over the read limit.
# Of the other 12,450, 12,438 agree in full, on 34,644 import paths. 10 are files
# that Go refuses and the grammar accepts, 8 with no package clause and 2 with
# `package _`: no import on either side, and only this reader says the header
# could not be read. 2 are compiler test inputs with a comma after an import
# (`import "math" ,`): this reader keeps the import before the comma, as
# requirement G3 asks. In no file did it report a path that Go's grammar does not
# make an import. All files together took about half a second.
def read_go_header(source: bytes) -> GoHeader:
    """Return the import paths of one Go file, read from its header."""
    text = source.decode("utf-8", "replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    lexer = _Lexer(text)
    specifiers: list[str] = []
    left_out = 0

    token = lexer.next()
    if token.kind == _END:
        return GoHeader([], 0, True)
    if token != (_IDENT, "package", False):
        return GoHeader([], 0, False)
    # Go refuses "package _", though "_" is a valid import alias.
    package_name = lexer.next()
    if not _is_name(package_name) or package_name.text == "_" or lexer.next().kind != _SEMI:
        return GoHeader([], 0, False)

    while True:
        token = lexer.next()
        if token != (_IDENT, "import", False):
            return GoHeader(specifiers, left_out, True)
        token = lexer.next()
        grouped = token.kind == "("
        if grouped:
            token = lexer.next()
        while not (grouped and token.kind == ")"):
            # An optional package name or "." before the path.
            if _is_name(token) or token.kind == ".":
                token = lexer.next()
            if token.kind != _STRING:
                return GoHeader(specifiers, left_out, False)
            _, value, has_backslash = token
            # A path with an escape is counted, not decoded: decoding would let
            # an escape spell text the plain-text predicate is meant to keep out.
            if not has_backslash and is_plain_specifier(value):
                specifiers.append(value)
            else:
                left_out += 1
            token = lexer.next()
            if not grouped:
                break
            if token.kind == _SEMI:
                token = lexer.next()
            elif token.kind != ")":
                return GoHeader(specifiers, left_out, False)
        if grouped:
            token = lexer.next()
        if token.kind != _SEMI:
            return GoHeader(specifiers, left_out, False)
