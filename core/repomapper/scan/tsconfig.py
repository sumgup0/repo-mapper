"""Read path aliases and build directories from the ``tsconfig.json`` files of a
scanned repository.

The one place that knows the format. It opens only scanned files and runs
nothing; ``ts_resolve.py`` matches imports against what it returns.

Requirement numbers (R15, ...) refer to
https://github.com/sumgup0/repo-mapper/blob/v1.0.3/docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any, NamedTuple

from .fsutil import is_binary
from .npm import load_json
from .ts_resolve import AliasTable, _join

# Real configs stay far below these. Past them a hostile one could make the scan
# slow or hold a lot of memory. The last counts rules and targets over the whole
# scan, because identical copies of a large config cost nothing in git.
_MAX_CONFIG_BYTES = 256 * 1024
_MAX_CONFIGS_IN_CHAIN = 20
_MAX_EXACT = 1000
_MAX_PATTERNS = 100
_MAX_TARGETS = 10
_MAX_TEXT = 200  # characters in one name or target
_MAX_RULES_PER_SCAN = 20_000

_DIRECTORIES = ("declarationDir", "outDir", "rootDir")

_UNREAD = "could not be read, path aliases in it not resolved"
_OVER_LIMIT = "too many or too long path aliases to follow, none of them resolved"
_BAD_CHAIN = "extends itself or too many configs, path aliases not resolved"
_BAD_BASE_URL = "its baseUrl is absolute, too long or uses ${configDir}, path aliases not resolved"

# A whole string, kept as it is, or the thing to remove. Strings come first
# because "@/*", the alias this module exists to read, holds a comment opener.
# An unclosed string or comment matches to the end, and strings never give back
# what they matched, so no input makes the search start over at every character.
_STRING = r'"(?:[^"\\]|\\.)*+(?:"|\\?\Z)'
_COMMENT_RE = re.compile(_STRING + r"|(?P<remove>//[^\n]*|/\*.*?(?:\*/|\Z))", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(_STRING + r"|(?P<remove>,)(?=\s*[}\]])", re.DOTALL)


def parse_jsonc(text: str) -> Any:
    """Parse JSON that may have comments and trailing commas, as TypeScript
    reads its configs. Raises only ``ValueError``, whatever is wrong."""
    text = _COMMENT_RE.sub(lambda match: " " if match["remove"] else match[0], text)
    return load_json(_TRAILING_COMMA_RE.sub(lambda match: "" if match["remove"] else match[0], text))


class _Rules(NamedTuple):
    """One ``paths`` option, read once and cut to what can be followed."""

    exact: dict[str, tuple[str, ...]]
    patterns: tuple[tuple[str, str, tuple[str, ...]], ...]


class _BaseUrl(NamedTuple):
    """A declared ``baseUrl``, which replaces an inherited one whatever it holds."""

    directory: str | None = None  # from the repository root; None when it unsets the option
    followed: bool = True  # False when it names a directory this version cannot tell


class _Config(NamedTuple):
    """What one file itself declares. Never the parsed file, which can be large."""

    extends: tuple[str | None, ...] = ()  # scanned files, or None for one that is not scanned
    base_url: _BaseUrl | None = None  # None when the file does not have the option
    rules: _Rules | None = None  # None when the file does not have ``paths``
    # The ones of _DIRECTORIES the file has, from the repository root; None for
    # one it unsets or that cannot be followed.
    directories: dict[str, str | None] = {}  # noqa: RUF012 (never changed)


class _Effective(NamedTuple):
    """What a file ends up with, its rules as the file that declares them."""

    rules_from: str | None = None
    base_url: _BaseUrl | None = None
    incomplete: bool = False


class _ChainError(Exception):
    """A config extends itself, or more configs than are followed."""


def load_alias_tables(root: Path, files: list[str]) -> tuple[dict[str, AliasTable], list[str]]:
    """Read the alias rules and build directories of every scanned
    ``tsconfig.json``.

    Returns ``(tables, warnings)``. Tables are keyed by directory, ``""`` for the
    root, and one is there for every such file, empty when it has no aliases or
    they could not be read: the nearest config governs a file either way.
    ``extends`` is followed only to scanned files.
    """
    reader = _Reader(root, frozenset(files))
    tables: dict[str, AliasTable] = {}
    paths = sorted(path for path in files if posixpath.basename(path) == "tsconfig.json")
    for path in paths:
        try:
            found = reader.effective(path)
        except _ChainError:
            reader.warnings.append(f"{path}: {_BAD_CHAIN}")
            found = _Effective()
        if found.base_url is not None and not found.base_url.followed:
            # The targets depend on it, so any other directory would be a guess.
            reader.warnings.append(f"{path}: {_BAD_BASE_URL}")
            found = _Effective()
        tables[posixpath.dirname(path)] = reader.table(found)
    # Only now, because this may read configs that no alias depends on. They must
    # not use up the limit on rules, and a warning about their aliases would be wrong.
    warnings = list(reader.warnings)
    for path in paths:
        outputs, source_root = reader.build_directories(path)
        directory = posixpath.dirname(path)
        tables[directory] = tables[directory]._replace(outputs=outputs, source_root=source_root)
    return tables, warnings


def _relative_only(rules: _Rules) -> _Rules:
    """Empty the rules with a target TypeScript refuses when there is no
    ``baseUrl``. The refused one may be where the import leads, so the other
    targets of its rule prove nothing."""

    def keep(targets: tuple[str, ...]) -> tuple[str, ...]:
        return targets if all(target.startswith(("./", "../")) for target in targets) else ()

    return _Rules(
        {name: keep(targets) for name, targets in rules.exact.items()},
        tuple((before, after, keep(targets)) for before, after, targets in rules.patterns),
    )


class _Reader:
    """Reads each config at most once for the scan."""

    def __init__(self, root: Path, files: frozenset[str]):
        self.root = root
        self.files = files
        self.warnings: list[str] = []
        self.rules_kept = 0
        self.configs: dict[str, _Config] = {}
        # Shared by every config that inherits them, so that many small configs
        # cannot multiply one large one.
        self.relative_rules: dict[str, _Rules] = {}

    def table(self, found: _Effective) -> AliasTable:
        base_url = found.base_url.directory if found.base_url is not None else None
        rules = self.config(found.rules_from).rules if found.rules_from is not None else None
        if found.rules_from is None or rules is None or not (rules.exact or rules.patterns):
            incomplete = found.incomplete and found.rules_from is None
            return AliasTable({}, (), base_url or "", base_url, incomplete)
        if base_url is not None:
            return AliasTable(rules.exact, rules.patterns, base_url, base_url, False)
        if found.rules_from not in self.relative_rules:
            self.relative_rules[found.rules_from] = _relative_only(rules)
        exact, patterns = self.relative_rules[found.rules_from]
        return AliasTable(exact, patterns, posixpath.dirname(found.rules_from), None, False)

    def effective(self, path: str) -> _Effective:
        """Apply ``extends``. ``paths`` and ``baseUrl`` are inherited apart from
        each other: the file's own, else the last ``extends`` entry that has it."""
        visited = 0

        def visit(path: str, trail: tuple[str, ...]) -> _Effective:
            nonlocal visited
            visited += 1
            if path in trail or visited > _MAX_CONFIGS_IN_CHAIN:
                raise _ChainError
            own = self.config(path)
            rules_from = path if own.rules is not None else None
            base_url, incomplete = own.base_url, False
            for base in reversed(own.extends):
                if rules_from is not None and base_url is not None:
                    break
                inherited = _Effective(incomplete=True) if base is None else visit(base, (*trail, path))
                rules_from = inherited.rules_from if rules_from is None else rules_from
                base_url = inherited.base_url if base_url is None else base_url
                incomplete = incomplete or inherited.incomplete
            return _Effective(rules_from, base_url, incomplete)

        return visit(path, ())

    def build_directories(self, path: str) -> tuple[tuple[str, ...], str | None]:
        """Where a config's build output goes, and the directory it mirrors."""
        declarations, output, source_root = (self._directory(path, option) for option in _DIRECTORIES)
        found = (directory for directory in (declarations, output) if directory is not None)
        return tuple(dict.fromkeys(found)), source_root

    def _directory(self, path: str, option: str) -> str | None:
        """One directory option, inherited like ``baseUrl``. A walk of its own, so
        that a chain broken further up does not cost the config its aliases.
        ``None`` when no config up to the limit has the option."""
        pending = [path]
        for _ in range(_MAX_CONFIGS_IN_CHAIN):
            if not pending:
                break
            own = self.config(pending.pop())
            if option in own.directories:
                return own.directories[option]
            pending.extend(base for base in own.extends if base is not None)  # the last first
        return None

    def config(self, path: str) -> _Config:
        if path not in self.configs:
            self.configs[path] = self._read(path)
        return self.configs[path]

    def _read(self, path: str) -> _Config:
        data = _load_object(self.root / path)
        if data is None:
            self.warnings.append(f"{path}: {_UNREAD}")
            return _Config()
        directory = posixpath.dirname(path)
        extends = data.get("extends")
        entries = extends if isinstance(extends, list) else [extends]
        # The last win, so those are kept. One more than is followed, so that a
        # longer list still counts as too many.
        bases = [entry for entry in entries if isinstance(entry, str)][-_MAX_CONFIGS_IN_CHAIN - 1 :]
        options = data.get("compilerOptions")
        options = options if isinstance(options, dict) else {}
        rules = None
        if "paths" in options:
            # Anything but an object holds no rule, and still replaces the inherited ones.
            rules = _index_paths(options["paths"] if isinstance(options["paths"], dict) else {})
            size = 0 if rules is None else _size(rules)
            if rules is None or self.rules_kept + size > _MAX_RULES_PER_SCAN:
                self.warnings.append(f"{path}: {_OVER_LIMIT}")
                rules = _Rules({}, ())
            else:
                self.rules_kept += size
        base_url = _read_base_url(directory, options["baseUrl"]) if "baseUrl" in options else None
        directories = {
            option: _read_directory(directory, options[option]) for option in _DIRECTORIES if option in options
        }
        return _Config(tuple(self._scanned(directory, base) for base in bases), base_url, rules, directories)

    def _scanned(self, directory: str, extends: str) -> str | None:
        """The scanned file an ``extends`` entry names, or ``None``. A package
        name is not followed: it leads into ``node_modules``, which is never
        scanned, or to a workspace package, which this version does not look up."""
        if not extends.startswith(("./", "../")):
            return None
        path = _join(directory, extends)
        return next((candidate for candidate in (path, path + ".json") if candidate in self.files), None)


def _read_base_url(directory: str, value: Any) -> _BaseUrl:
    """``null`` unsets the option, and TypeScript reads a value of the wrong
    kind the same way."""
    if not isinstance(value, str):
        return _BaseUrl()
    if len(value) > _MAX_TEXT or value.startswith(("/", "${")):
        return _BaseUrl(followed=False)
    return _BaseUrl(_join(directory, value))


def _read_directory(directory: str, value: Any) -> str | None:
    """A directory option, or ``None`` when it is unset or cannot be followed."""
    if not isinstance(value, str) or not value or len(value) > _MAX_TEXT or value.startswith(("/", "${")):
        return None
    return _join(directory, value)


def _load_object(path: Path) -> dict[str, Any] | None:
    if is_binary(path):
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read(_MAX_CONFIG_BYTES + 1)
        data = parse_jsonc(raw.decode("utf-8", "replace")) if len(raw) <= _MAX_CONFIG_BYTES else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _size(rules: _Rules) -> int:
    targets = [*rules.exact.values(), *(targets for _before, _after, targets in rules.patterns)]
    return len(targets) + sum(map(len, targets))


def _index_paths(paths: dict[str, Any]) -> _Rules | None:
    """Read a ``paths`` option once, or ``None`` when it is over a limit. A name
    with two stars or a value that is not a list is no rule, as in TypeScript."""
    exact: dict[str, tuple[str, ...]] = {}
    patterns: list[tuple[str, str, tuple[str, ...]]] = []
    for name, value in paths.items():
        if not isinstance(value, list) or name.count("*") > 1:
            continue
        if len(name) > _MAX_TEXT or len(value) > _MAX_TARGETS:
            return None
        targets = tuple(target for target in value if isinstance(target, str) and target)
        if any(len(target) > _MAX_TEXT for target in targets):
            return None
        # ${configDir} is the directory of the config being used, which this version
        # does not follow. It may be where the import leads, as may an absolute
        # path, so the other targets of the rule then prove nothing.
        if any(target.startswith(("${", "/")) for target in targets):
            targets = ()
        if "*" in name:
            before, after = name.split("*")
            patterns.append((before, after, targets))
        else:
            exact[name] = targets
        if len(exact) > _MAX_EXACT or len(patterns) > _MAX_PATTERNS:
            return None
    # TypeScript takes the longest text before the star, the first on a tie.
    patterns.sort(key=lambda pattern: len(pattern[0]), reverse=True)
    return _Rules(exact, tuple(patterns))
