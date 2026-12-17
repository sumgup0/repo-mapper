"""TOML manifest parsing (``pyproject.toml``, ``Cargo.toml``).

Split out from ``manifests.py`` because TOML parsing has a stdlib-presence
wrinkle the other formats don't: ``tomllib`` only exists in the standard
library from Python 3.11 onward. Since this project supports Python >= 3.9
and stays stdlib-only (no third-party ``tomli`` backport dependency), a
missing ``tomllib`` must degrade gracefully rather than making TOML manifests
unparseable on older interpreters.

With ``tomllib`` available, parsing is exact: the TOML is fully parsed and
dependency names are read out of the known dependency tables/arrays for each
ecosystem. Without it, a conservative regex-based scan recovers the *obvious*
cases (a `dependencies = [...]` array, or a `[dependencies]`-style table with
`name = "version"` / `name = {...}` entries) — good enough to surface real
dependency names for the common case, but explicitly marked
``"confidence": "low"`` with a `warnings` note, since regex-over-TOML cannot
handle every valid TOML construct (multiline arrays with trailing commas
split unusually, dotted keys, etc.) the way a real parser can.
"""

from __future__ import annotations

import re
from typing import Any

from .fsutil import MAX_READ_BYTES
from .manifests import strip_dependency_name

try:
    import tomllib
except ImportError:  # Python < 3.11: no stdlib TOML parser available.
    tomllib = None  # type: ignore[assignment]

_FALLBACK_WARNING = "TOML parsed without tomllib (best-effort)"

# Most parts a dotted key or table header may have. tomllib needs memory in
# proportion to the square of this: an 8 KB key took 65 MB, and a 400 KB one
# reached 48 GB before it was stopped (2026-12-17). Up to 32 parts, memory grows
# only with the size of the file. Real manifests use fewer than ten.
MAX_KEY_PARTS = 32

# Splits TOML into what matters for counting key parts. Every alternative also
# matches when its closing quote is missing, so that no text is ever scanned
# twice: this runs on hostile input and has to stay linear.
_KEY_TOKEN_RE = re.compile(
    r"""
      (?P<skip> \#[^\n]*
              | \"{3} (?:[^\\]|\\.)*? (?: \"{3,5} | \\?\Z )
              | '{3} .*? (?: '{3,5} | \Z ) )
    | (?P<part> [A-Za-z0-9_-]+
              | \" (?:[^"\\\n]|\\.)* \"?
              | ' [^'\n]* '? )
    | (?P<space> [ \t]+ )
    | (?P<dot> \. )
    """,
    re.VERBOSE | re.DOTALL,
)

# Packages that show up as dependency-table keys but are not real
# dependencies (they describe the interpreter itself).
_NON_DEPENDENCY_KEYS = frozenset({"python"})


def _has_oversized_key(text: str) -> bool:
    """Whether any dotted key has more than ``MAX_KEY_PARTS`` parts, without
    parsing the TOML. Dots inside strings and comments do not count."""
    parts, after_dot = 0, False
    for token in _KEY_TOKEN_RE.finditer(text):
        if token.lastgroup == "part":
            parts = parts + 1 if after_dot else 1
            after_dot = False
            if parts > MAX_KEY_PARTS:
                return True
        elif token.lastgroup == "dot":
            after_dot = parts > 0
        elif token.lastgroup == "skip":
            parts, after_dot = 0, False
    return False


def parse_toml(text: str) -> dict[str, Any] | None:
    """Parse TOML from a scanned repository, or return ``None``.

    The one place ``tomllib`` is called, because it is not hardened against
    hostile input. ``None`` means there is no parser (Python below 3.11), the
    text is malformed, or it is refused: too large, a key with too many parts,
    nesting too deep, or an integer too long to convert.
    """
    if tomllib is None or len(text) > MAX_READ_BYTES or _has_oversized_key(text):
        return None
    try:
        data: dict[str, Any] = tomllib.loads(text.removeprefix("\ufeff"))
    # TOMLDecodeError is a ValueError, and so is an integer past the limit.
    except (ValueError, RecursionError):
        return None
    return data


def _empty_toml_result(relpath: str, ecosystem: str) -> dict[str, Any]:
    return {
        "path": relpath,
        "ecosystem": ecosystem,
        "declared_dependencies": [],
        "scripts": {},
    }


def _names_from_table(table: Any) -> list[str]:
    """Return dependency names from a TOML table mapping name -> version/spec.

    Works whether values are plain version strings (``click = "^8.0"``) or
    inline tables (``requests = {version = "^2.25", extras = [...]}``) —
    either way the *key* is the bare dependency name, so no stripping is
    needed here (unlike the PEP 508 array case).
    """
    if not isinstance(table, dict):
        return []
    return [name for name in table if name not in _NON_DEPENDENCY_KEYS]


def _names_from_pep508_array(entries: Any) -> list[str]:
    """Return bare dependency names from a PEP 621 ``dependencies = [...]`` array."""
    if not isinstance(entries, list):
        return []
    names = []
    for entry in entries:
        if isinstance(entry, str):
            name = strip_dependency_name(entry)
            if name:
                names.append(name)
    return names


def _names_from_grouped_arrays(groups: Any) -> list[str]:
    """Return bare names from a ``{group: [requirement, ...]}`` mapping.

    The shape shared by PEP 621 ``[project.optional-dependencies]`` and PEP
    735 ``[dependency-groups]``: a table whose values are arrays of PEP 508
    requirement strings. A package listed only in an extra or a dev group is
    still a **declared** dependency of the repository -- it is the install
    that is conditional, not the declaration -- and treating it as undeclared
    made every test-only import look unaccounted for.

    Junk shapes yield nothing rather than raising, matching this parser's
    never-raise contract: a non-mapping ``groups``, or a group whose value is
    not an array, is skipped.
    """
    if not isinstance(groups, dict):
        return []
    names: list[str] = []
    for entries in groups.values():
        names.extend(_names_from_pep508_array(entries))
    return names


def _parse_pyproject_with_tomllib(text: str, relpath: str) -> dict[str, Any]:
    data = parse_toml(text)
    if data is None:
        result = _empty_toml_result(relpath, "pypi")
        result["warnings"] = ["pyproject.toml could not be parsed as TOML"]
        return result

    names = set()
    project = data.get("project")
    if isinstance(project, dict):
        names.update(_names_from_pep508_array(project.get("dependencies")))
        names.update(_names_from_grouped_arrays(project.get("optional-dependencies")))

    # PEP 735 dependency groups (`[dependency-groups]`), the newer spelling of
    # the same idea as extras. Entries may also be `{include-group = "..."}`
    # tables rather than requirement strings; those carry no package name of
    # their own and are skipped by _names_from_pep508_array's str check --
    # the group they reference is itself parsed here anyway.
    names.update(_names_from_grouped_arrays(data.get("dependency-groups")))

    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            names.update(_names_from_table(poetry.get("dependencies")))
            # Poetry's equivalent of extras:
            # `[tool.poetry.group.<name>.dependencies]`, one table per group.
            groups = poetry.get("group")
            if isinstance(groups, dict):
                for group in groups.values():
                    if isinstance(group, dict):
                        names.update(_names_from_table(group.get("dependencies")))

    return {
        "path": relpath,
        "ecosystem": "pypi",
        "declared_dependencies": sorted(names),
        "scripts": {},
    }


def _parse_cargo_with_tomllib(text: str, relpath: str) -> dict[str, Any]:
    data = parse_toml(text)
    if data is None:
        result = _empty_toml_result(relpath, "cargo")
        result["warnings"] = ["Cargo.toml could not be parsed as TOML"]
        return result

    names = set(_names_from_table(data.get("dependencies")))
    return {
        "path": relpath,
        "ecosystem": "cargo",
        "declared_dependencies": sorted(names),
        "scripts": {},
    }


# --- Fallback (no tomllib) -------------------------------------------------
#
# A conservative line/regex scan over the raw TOML text. It only looks for
# the shapes real manifests use in practice: a `dependencies = [ ... ]` array
# (possibly multi-line) and `[dependencies]` / `[tool.poetry.dependencies]`
# table bodies (each `name = ...` line up to the next `[section]` header).
# Never raises; an unrecognized/empty file just yields no dependencies.

# Captures the bracketed body of a top-level `dependencies = [...]` array,
# tolerating newlines inside the brackets (DOTALL) and a `[project]`-style
# preceding key.
_DEP_ARRAY_RE = re.compile(r"dependencies\s*=\s*\[(.*?)\]", re.DOTALL)
# Pulls each quoted string out of an array body, single- or double-quoted.
_QUOTED_STRING_RE = re.compile(r"""["']([^"']+)["']""")
# Matches the start of any line that could open another table, used to find
# where a table body ends. Deliberately broad: `[[array.of.tables]]`, a quoted
# key and a trailing comment all count. Missing one would report the next
# table's keys as dependencies, while stopping early only loses names.
_SECTION_HEADER_RE = re.compile(r"^\s*\[", re.MULTILINE)
# Matches a `name = ...` assignment at the start of a line within a table
# body (bare TOML keys are alphanumeric/underscore/hyphen).
_TABLE_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=", re.MULTILINE)


def _table_body(text: str, section_name: str) -> str:
    """Return the text between a ``[section_name]`` header and the next header."""
    pattern = re.compile(r"^\s*\[\s*" + re.escape(section_name) + r"\s*\]\s*$", re.MULTILINE)
    match = pattern.search(text)
    if not match:
        return ""
    start = match.end()
    next_header = _SECTION_HEADER_RE.search(text, start)
    end = next_header.start() if next_header else len(text)
    return text[start:end]


def _names_from_dep_array_fallback(text: str) -> list[str]:
    names = []
    for array_match in _DEP_ARRAY_RE.finditer(text):
        for quoted in _QUOTED_STRING_RE.finditer(array_match.group(1)):
            name = strip_dependency_name(quoted.group(1))
            if name:
                names.append(name)
    return names


def _names_from_table_fallback(body: str) -> list[str]:
    names = []
    for key_match in _TABLE_KEY_RE.finditer(body):
        key = key_match.group(1)
        if key not in _NON_DEPENDENCY_KEYS:
            names.append(key)
    return names


def _parse_pyproject_fallback(text: str, relpath: str) -> dict[str, Any]:
    names = set(_names_from_dep_array_fallback(text))
    names.update(_names_from_table_fallback(_table_body(text, "tool.poetry.dependencies")))
    return {
        "path": relpath,
        "ecosystem": "pypi",
        "declared_dependencies": sorted(names),
        "scripts": {},
        "confidence": "low",
        "warnings": [_FALLBACK_WARNING],
    }


def _parse_cargo_fallback(text: str, relpath: str) -> dict[str, Any]:
    names = set(_names_from_table_fallback(_table_body(text, "dependencies")))
    return {
        "path": relpath,
        "ecosystem": "cargo",
        "declared_dependencies": sorted(names),
        "scripts": {},
        "confidence": "low",
        "warnings": [_FALLBACK_WARNING],
    }


def parse_pyproject_toml(text: str, relpath: str) -> dict[str, Any]:
    """Parse a ``pyproject.toml`` into the standard manifest record shape.

    Reads PEP 621 ``[project].dependencies`` (an array of PEP 508 strings,
    stripped to bare names) and ``[tool.poetry.dependencies]`` (a table whose
    keys are already bare package names; ``python`` is excluded since it
    names the interpreter constraint, not a dependency).

    When ``tomllib`` is unavailable (Python < 3.11), falls back to a
    best-effort regex scan of the same two shapes and marks the result
    ``"confidence": "low"`` with an explanatory ``warnings`` entry — see the
    module docstring for why this can't be as reliable as real parsing.
    """
    if tomllib is not None:
        return _parse_pyproject_with_tomllib(text, relpath)
    return _parse_pyproject_fallback(text, relpath)


def parse_cargo_toml(text: str, relpath: str) -> dict[str, Any]:
    """Parse a ``Cargo.toml`` into the standard manifest record shape.

    Reads the ``[dependencies]`` table (keys are bare crate names, whether
    the value is a plain version string or an inline table with
    ``version``/``features``).

    Falls back to a best-effort regex scan when ``tomllib`` is unavailable,
    same caveats as :func:`parse_pyproject_toml`.
    """
    if tomllib is not None:
        return _parse_cargo_with_tomllib(text, relpath)
    return _parse_cargo_fallback(text, relpath)
