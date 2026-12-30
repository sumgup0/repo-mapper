"""The shape of one import edge, shared by every language's scanner.

A scanner for a language reads specifiers out of its files and resolves each
one; what it then writes into ``import_edges[]`` is the same record whatever the
language. The record, the values its fields may take and the limits every
scanner keeps are here, so a new language adds a resolver and not another copy
of them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal, NamedTuple

from .languages import detect_language
from .warning import ScanWarning

# resolved: leads to something in the scan. external: the language's own
# library or runtime. third_party: a dependency a manifest of the repository
# declares. unresolved: none of these could be shown.
Resolution = Literal["resolved", "unresolved", "external", "third_party"]
Confidence = Literal["high", "low"]

# For these languages a resolved ``to_path`` names a package directory, "." for
# the scan root, and not a file (schema 1.4): a Go import names a package, and a
# package is a directory.
DIRECTORY_TARGET_LANGUAGES = frozenset({"go"})

# Dependency names kept from one manifest and from all manifests of a scan, for
# deciding whether an import is a declared dependency. Real manifests declare a
# few hundred. The second counts over the whole scan, because identical copies
# of a large manifest cost nothing in git. A manifest past either is not used,
# as one over the read limit is not.
MAX_DECLARED_NAMES_PER_MANIFEST = 5000
MAX_DECLARED_NAMES_PER_SCAN = 200_000


class EdgeTarget(NamedTuple):
    """Where a specifier leads: the fields of an edge that resolving it decides."""

    to_path: str | None
    resolution: Resolution
    confidence: Confidence
    # Why, in the resolver's own words, for the scanner that counts its
    # warnings by it. Not written into the map.
    reason: str = ""


def import_edge(from_path: str, raw_specifier: str, lang: str, target: EdgeTarget) -> dict[str, Any]:
    """One ``import_edges[]`` record."""
    return {
        "from_path": from_path,
        "to_path": target.to_path,
        "raw_specifier": raw_specifier,
        "lang": lang,
        "resolution": target.resolution,
        "confidence": target.confidence,
    }


# Languages with an import or module concept that no scanner reads yet: a user
# could plausibly expect dependency edges from their files. Config, doc and
# build classifications of languages.py (yaml, toml, json, markdown, dockerfile,
# make) are left out, so a stray README or config file never draws the note
# below. A language leaves this set when its scanner arrives.
_LANGUAGES_WITHOUT_EDGES = frozenset({"rust", "java", "ruby", "php", "csharp", "kotlin", "swift", "c", "cpp", "shell"})

_SCOPE_WARNING = (
    "cross-language import resolution not implemented: import edges come only from Python and Go, "
    "and from TypeScript and JavaScript when their optional parser runs"
)


def scope_warnings(files: Iterable[str]) -> list[ScanWarning]:
    """One note, when ``files`` hold source in a language no scanner reads.

    Those files give no edges at all, so the note makes the omission explicit
    rather than silent. It is about the scan as a whole, and names no file.
    """
    if any(detect_language(path) in _LANGUAGES_WITHOUT_EDGES for path in files):
        return [ScanWarning(_SCOPE_WARNING)]
    return []
