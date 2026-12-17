"""Extract TypeScript import specifiers with tree-sitter, when it is installed.

Optional by design (decision D8): nothing here is imported at module load, a
missing or untested install is reported as a reason instead of raised, and the
rest of the scanner never sees a tree-sitter type. Where a specifier leads is
decided elsewhere, in ``ts_resolve.py``, without tree-sitter.

Requirement numbers refer to
``docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md``.
"""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Callable, NamedTuple

# Lowest version accepted and lowest refused, as (major, minor). tree-sitter has
# broken its Python API in minor releases, so only versions the test suite runs
# against are used (R2).
_TESTED_VERSIONS = {
    "tree-sitter": ((0, 26), (0, 28)),
    "tree-sitter-typescript": ((0, 23), (0, 24)),
}

_MAX_SPECIFIER_LENGTH = 200

# Prefixes that runtimes and build tools use for modules. A specifier with any
# other one is treated as a URL: a list of URL schemes to refuse would have to
# know every spelling, such as https:user:password@host without slashes.
_MODULE_SCHEMES = frozenset({"astro", "bun", "cloudflare", "deno", "jsr", "node", "npm", "virtual"})


class Extraction(NamedTuple):
    """The imports of one file."""

    specifiers: list[str]
    left_out: int
    has_errors: bool


Extractor = Callable[[bytes, bool], Extraction]


class TsAccelerator(NamedTuple):
    """A working install: its versions, for ``tool_versions``, and a function
    from ``(source, is_tsx)`` to the file's imports."""

    versions: dict[str, str]
    extract: Extractor


def is_plain_specifier(specifier: str) -> bool:
    """R20. Whether a specifier looks like a path or a name and may go into the
    map. It is a string in the source, so it can hold any text.

    ``isprintable`` is an allow-list: it also refuses invisible and text-reversing
    characters, which could make one path look like another. A backslash starts an
    escape, which could hide the rest from this check. A URL can carry credentials
    or a whole program, so a colon is accepted only after a known module prefix.
    """
    scheme, colon, rest = specifier.partition(":")
    return (
        0 < len(specifier) <= _MAX_SPECIFIER_LENGTH
        and specifier.isprintable()
        and not any(text in specifier for text in (" ", "\\", "//"))
        and (not colon or (scheme in _MODULE_SCHEMES and ":" not in rest))
    )


def _minor_version(text: str) -> tuple[int, int] | None:
    match = re.match(r"(\d+)\.(\d+)", text)
    return (int(match.group(1)), int(match.group(2))) if match else None


def detect_ts_accelerator() -> tuple[TsAccelerator | None, str]:
    """Return ``(accelerator, "")``, or ``(None, reason)`` if it cannot be used."""
    versions = {}
    for package, (lowest, refused) in _TESTED_VERSIONS.items():
        try:
            installed = version(package)
        except PackageNotFoundError:
            return None, "not installed"
        found = _minor_version(installed)
        if found is None or not lowest <= found < refused:
            tested = f">={lowest[0]}.{lowest[1]},<{refused[0]}.{refused[1]}"
            return None, f"{package} {installed} is outside the tested range {tested}"
        versions[package.replace("-", "_")] = installed
    try:
        extract = _load_extractor()
    except Exception:
        # Loading runs compiled code from another project, and an incompatible
        # build can fail in any way. The scan must go on without it.
        return None, "could not be loaded"
    return TsAccelerator(versions, extract), ""


def _load_extractor() -> Extractor:
    import tree_sitter
    import tree_sitter_typescript

    parsers = {
        False: tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_typescript())),
        True: tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_tsx())),
    }

    def extract(source: bytes, is_tsx: bool) -> Extraction:
        root = parsers[is_tsx].parse(source).root_node
        specifiers, left_out = [], 0
        for specifier in _walk_specifiers(root):
            if is_plain_specifier(specifier):
                specifiers.append(specifier)
            else:
                left_out += 1
        return Extraction(specifiers, left_out, root.has_error)

    return extract


def _walk_specifiers(root: Any) -> list[str]:
    """Collect specifiers in source order by visiting every node once.

    Not a tree-sitter query: the time one takes grows with the square of the size
    of a malformed file, 31 seconds for 200 KB of open brackets (2026-12-17). Not
    recursion either, because the tree is as deep as the file wants it to be.
    """
    found = []
    cursor = root.walk()
    while True:
        node = cursor.node
        if node.type in ("import_statement", "export_statement", "call_expression"):
            specifier = _specifier_of(node)
            if specifier is not None:
                found.append(specifier)
        if cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return found


def _specifier_of(node: Any) -> str | None:
    """The module a statement or call imports, or ``None`` if it does not import
    one by a plain string (R7)."""
    if node.type == "call_expression":
        function = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        if function is None or arguments is None or arguments.type != "arguments":
            return None
        values = [child for child in arguments.named_children if child.type != "comment"]
        # import() may take options after the specifier, require() takes one argument.
        is_import = function.type == "import" and len(values) >= 1
        is_require = function.type == "identifier" and function.text == b"require" and len(values) == 1
        return _string_value(values[0]) if is_import or is_require else None

    source = node.child_by_field_name("source")
    if source is None and node.type == "import_statement":
        # import x = require("./x")
        clause = next((child for child in node.named_children if child.type == "import_require_clause"), None)
        source = clause.child_by_field_name("source") if clause is not None else None
    return _string_value(source)


def _string_value(node: Any) -> str | None:
    if node is None or node.type != "string":
        return None
    text: str = node.text.decode("utf-8", "replace")
    return text[1:-1]
