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
JSON line, ``{"specifiers": [...], "has_errors": bool, "exports": [...],
"exports_left_out": int}``. ``exports`` are the names the file's top-level
export statements give it (schema 1.3); ``exports_left_out`` counts the export
statements whose name could not be recorded.

Requirement numbers refer to
https://github.com/sumgup0/repo-mapper/blob/v1.0.3/docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md
"""

from __future__ import annotations

import json
import sys
from typing import Any


def walk_specifiers(root: Any) -> tuple[list[str], int | None]:
    """Collect specifiers in source order by visiting every node once, keeping
    only those before the first parse error, and return them with that
    error's start byte (``None`` if the file has none). Recovery after an error can read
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
                kept = [specifier for start, specifier in found if first_error is None or start < first_error]
                return kept, first_error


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


# Declarations whose ``name`` field is the name an ``export`` gives them.
_NAMED_DECLARATIONS = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "function_signature",
        "class_declaration",
        "abstract_class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
        "internal_module",
        "module",
    }
)
_NAME_NODES = ("identifier", "type_identifier")


def exported_names(root: Any, first_error: int | None) -> tuple[list[str], int]:
    """The names the file's top-level export statements give it, in source
    order, and how many export statements had a name that could not be
    recorded. Statements from the first parse error on are skipped, as for
    imports.

    Only the top level is read, so this is a loop over the root's children,
    not a walk of the tree. Left out without being counted, because nothing at
    the top level is lost or there is no name: ``export ... from`` and
    ``export *`` (an in-repository name is recorded where it is declared),
    anonymous default exports, ``declare module "x"`` and ``declare global``
    blocks, and class or namespace members.
    """
    names: list[str] = []
    left_out = 0
    for statement in root.named_children:
        if statement.type != "export_statement":
            continue
        # A statement that holds the first error starts before it, but its
        # names were read by the parser's recovery too.
        if statement.has_error or (first_error is not None and statement.start_byte >= first_error):
            break
        if statement.child_by_field_name("source") is not None:
            continue
        found, missing = _names_of_export(statement)
        names.extend(found)
        left_out += missing
    return names, left_out


def _names_of_export(statement: Any) -> tuple[list[str], int]:
    declaration = statement.child_by_field_name("declaration")
    if declaration is not None and declaration.type == "ambient_declaration":
        declaration = next((child for child in declaration.named_children if child.type != "comment"), None)
        if declaration is None:
            return [], 0
    if declaration is not None:
        return _names_of_declaration(declaration)
    if any(child.type == "default" for child in statement.children):
        value = statement.child_by_field_name("value")
        return ([_text(value)], 0) if value is not None and value.type == "identifier" else ([], 0)
    clause = next((child for child in statement.named_children if child.type == "export_clause"), None)
    if clause is not None:
        return _names_of_clause(clause)
    # export = x, export import A = B.C, and anything this grammar adds later.
    return [], 1


def _names_of_declaration(declaration: Any) -> tuple[list[str], int]:
    if declaration.type in _NAMED_DECLARATIONS:
        name = declaration.child_by_field_name("name")
        if name is not None and name.type in _NAME_NODES:
            return [_text(name)], 0
        # A module named by a string augments another module: no name here. A
        # dotted one (namespace A.B) does export something, so it is counted.
        return [], int(name is not None and name.type != "string")
    if declaration.type in ("lexical_declaration", "variable_declaration"):
        names, left_out = [], 0
        for declarator in declaration.named_children:
            if declarator.type != "variable_declarator":
                continue
            name = declarator.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                names.append(_text(name))
            else:
                left_out += 1  # destructuring
        return names, left_out
    return [], 1


def _names_of_clause(clause: Any) -> tuple[list[str], int]:
    """``export { a, b as c }``: the exported name, except that ``a as default``
    records ``a``, as ``export default a`` does."""
    names, left_out = [], 0
    for specifier in clause.named_children:
        if specifier.type != "export_specifier":
            continue
        name = specifier.child_by_field_name("name")
        alias = specifier.child_by_field_name("alias")
        chosen = alias if alias is not None and alias.text != b"default" else name
        if chosen is not None and chosen.type in _NAME_NODES:
            names.append(_text(chosen))
        else:
            left_out += 1  # a string name, such as c as "quoted"
    return names, left_out


def _text(node: Any) -> str:
    return str(node.text.decode("utf-8", "replace"))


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
        specifiers, first_error = walk_specifiers(root)
        exports, exports_left_out = exported_names(root, first_error)
        reply = {
            "specifiers": specifiers,
            "has_errors": root.has_error,
            "exports": exports,
            "exports_left_out": exports_left_out,
        }
        stdout.write(json.dumps(reply).encode("ascii") + b"\n")
        stdout.flush()
        # Before the next read: the memory limit covers the worker's whole life,
        # and holding this tree while parsing the next file halved the budget.
        del source, root, reply


if __name__ == "__main__":
    main()
