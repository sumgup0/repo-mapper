"""Helpers shared by the test_ts_resolve*.py files."""

from __future__ import annotations

from repomapper.scan.ts_resolve import AliasTable, build_context, resolve_specifier


def _resolve(specifier, files, *, from_path="src/a.ts", packages=None):
    context = build_context([from_path, *files], packages or {})
    result = resolve_specifier(from_path, specifier, context)
    return result.to_path, result.resolution, result.confidence


_CORE_BUILD = AliasTable({}, (), "", None, False, ("packages/core/dist",), "packages/core/src")
