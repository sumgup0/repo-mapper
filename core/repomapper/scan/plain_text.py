"""Decide which text chosen by a scanned repository may enter repo-map.json.

This is the one place that makes that decision: every new repo-derived string
field must be admitted through one of the predicates or functions here.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from .secrets import redact

_MAX_SPECIFIER_LENGTH = 200

# Free text, such as a script command line, longer than this is left out
# rather than cut: a cut could split a credential the redactor would have
# recognized whole.
MAX_TEXT_LENGTH = 2000

# Prefixes that runtimes and build tools use for modules. A specifier with any
# other one is treated as a URL: a list of URL schemes to refuse would have to
# know every spelling, such as https:user:password@host without slashes.
# Letters that print as blank space, and the character invalid UTF-8 turns into.
_INVISIBLE_LETTERS = frozenset("\u115f\u1160\u3164\uffa0\u2800\ufffd")

_MODULE_SCHEMES = frozenset({"astro", "bun", "cloudflare", "deno", "jsr", "node", "npm", "virtual"})


def is_plain_specifier(specifier: str) -> bool:
    """R20. Whether a specifier looks like a path or a name and may go into the
    map. It is a string in the source, so it can hold any text.

    Characters are allowed, not refused: printable ASCII except space, backslash,
    quotes and angle brackets, and outside ASCII only letters and digits. That
    keeps out escapes, markup, and invisible or text-reversing characters that
    could make one path look like another. A URL can carry credentials or a whole
    program, so a colon is accepted only after a known module prefix, and nothing
    the secret scanner recognizes is let through.
    """
    scheme, colon, rest = specifier.partition(":")
    return (
        0 < len(specifier) <= _MAX_SPECIFIER_LENGTH
        and all(map(_is_plain_character, specifier))
        and "//" not in specifier
        and (not colon or (scheme in _MODULE_SCHEMES and ":" not in rest))
        and not redact(specifier)[1]
    )


def is_plain_name(name: Any) -> bool:
    """Whether an exported name may go into the map: an identifier of at most
    200 characters, made of ASCII letters, digits, ``_`` and ``$`` or of
    letters and digits outside ASCII, not starting with a digit, and nothing
    the secret scanner recognizes. The parser keeps an escape such as
    ``\\u0061`` as written, so an escaped name is never plain."""
    return (
        isinstance(name, str)
        and 0 < len(name) <= _MAX_SPECIFIER_LENGTH
        and not name[0].isdigit()
        and all(map(_is_name_character, name))
        and not redact(name)[1]
    )


def is_plain_label(text: Any) -> bool:
    """A dependency name, script name or config key.

    The characters of a plain specifier, at most 200 of them, no ``//`` and
    nothing the secret scanner recognizes. Unlike a specifier, colons are
    accepted: npm script names (``test:unit:watch``) and Maven coordinates
    (``group:artifact``) use them. A colon with an ``@`` after it is refused,
    because a URL can be written without its slashes and that is the shape
    of ``user:password@host``.
    """
    return (
        isinstance(text, str)
        and 0 < len(text) <= _MAX_SPECIFIER_LENGTH
        and all(map(_is_plain_character, text))
        and "//" not in text
        and "@" not in text.partition(":")[2]
        and not redact(text)[1]
    )


def redacted_text(text: Any, max_length: int = MAX_TEXT_LENGTH) -> str | None:
    """Free text such as a script command line, with recognized secrets replaced.

    ``None`` when ``text`` is not a string, is longer than ``max_length``, or
    holds a character that does not print (control characters, line breaks,
    text-direction controls) or prints as blank space; such text is left out
    whole, because no part of it can be shown as written.
    """
    if not isinstance(text, str) or len(text) > max_length:
        return None
    if not all(character.isprintable() and character not in _INVISIBLE_LETTERS for character in text):
        return None
    return redact(text)[0]


def _is_name_character(character: str) -> bool:
    if character.isascii():
        return character.isalnum() or character in "_$"
    return unicodedata.category(character)[0] in "LN" and character not in _INVISIBLE_LETTERS


def _is_plain_character(character: str) -> bool:
    if character.isascii():
        return character.isprintable() and character not in " \\'\"`<>"
    return unicodedata.category(character)[0] in "LN" and character not in _INVISIBLE_LETTERS
