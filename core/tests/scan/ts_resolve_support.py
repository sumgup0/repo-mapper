"""Helpers shared by the test_ts_resolve*.py files."""

from __future__ import annotations

from repomapper.scan.ts_resolve import AliasTable, build_context, resolve_specifier, summarize_package


def summarized_context(files, packages, aliases=None):
    """``build_context`` for parsed ``package.json`` dicts, each summarized first
    as the scanner does."""
    return build_context(files, {directory: summarize_package(data) for directory, data in packages.items()}, aliases)


def _resolve(specifier, files, *, from_path="src/a.ts", packages=None):
    result = resolve_specifier(from_path, specifier, summarized_context([from_path, *files], packages or {}))
    return result.to_path, result.resolution, result.confidence


_CORE_BUILD = AliasTable({}, (), "", None, False, ("packages/core/dist",), "packages/core/src")
