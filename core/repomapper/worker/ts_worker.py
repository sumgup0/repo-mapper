"""Extract TypeScript import specifiers in a separate, limited process.

Started by ``repomapper.scan.ts_accelerator.WorkerExtractor``, never imported.
tree-sitter can be made to overflow its stack or exhaust memory by a few hundred
KB of hostile source (measured 2026-12-17), and neither can be caught inside the
process that suffers it. So the parent puts this one under a memory limit and a
time limit, and a file that kills it costs only that file.

The folder holds nothing else, because Python puts a script's own folder first on
its import path.

Protocol, repeated until stdin closes: the parent sends a 4-byte big-endian
length, one byte that is 1 for TSX, and the source. This process answers with one
JSON line, ``{"specifiers": [...], "has_errors": bool}``.

Requirement numbers refer to
``docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md``.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def walk_specifiers(root: Any) -> list[str]:
    """Collect specifiers in source order by visiting every node once, keeping
    only those before the first parse error. Recovery after an error can read
    text, such as the inside of an unclosed template string, as an import that
    is not one (review, 2026-12-17).

    Not a tree-sitter query: the time one takes grows with the square of the size
    of a malformed file, 31 seconds for 200 KB of open brackets (2026-12-17). Not
    recursion either, because the tree is as deep as the file wants it to be.
    """
    found = []
    first_error = None
    cursor = root.walk()
    while True:
        node = cursor.node
        if node.type == "ERROR" or node.is_missing:
            if first_error is None or node.start_byte < first_error:
                first_error = node.start_byte
        elif node.type in ("import_statement", "export_statement", "call_expression"):
            specifier = _specifier_of(node)
            if specifier is not None:
                found.append((node.start_byte, specifier))
        if cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return [specifier for start, specifier in found if first_error is None or start < first_error]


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
    """The text of a string literal, or ``None`` if the source never closed it.
    The parser then adds an invisible closing quote, so the text ends in a real
    character and cutting off two quotes would shorten the path."""
    if node is None or node.type != "string" or node.has_error:
        return None
    text: str = node.text.decode("utf-8", "replace")
    if len(text) < 2 or text[0] != text[-1] or text[0] not in "'\"":
        return None
    return text[1:-1]


def main() -> None:
    import tree_sitter
    import tree_sitter_typescript

    parsers = {
        False: tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_typescript())),
        True: tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_tsx())),
    }
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    while True:
        header = stdin.read(5)
        if len(header) < 5:
            return
        source = stdin.read(int.from_bytes(header[:4], "big"))
        root = parsers[header[4] == 1].parse(source).root_node
        reply = {"specifiers": walk_specifiers(root), "has_errors": root.has_error}
        stdout.write(json.dumps(reply).encode("ascii") + b"\n")
        stdout.flush()
        # Before the next read: the memory limit covers the worker's whole life,
        # and holding this tree while parsing the next file halved the budget.
        del source, root, reply


if __name__ == "__main__":
    main()
