"""Python import graph: module map + ``ast``-based edge extraction.

This is the anti-hallucination-critical scanner module (design doc §3 C4):
the only import edges ever reported as ``"resolved"`` are Python edges whose
target is a real ``.py`` file present in the scanned file list, derived via
``ast`` — never guessed, never regex-pattern-matched across languages.
Everything else is reported without a target file, under the label that says
how much is known about it: ``"external"`` (stdlib), ``"third_party"`` (not
in the scanned set, but a dependency this repository declares in its own
manifests) or ``"unresolved"`` (nothing accounts for it -- an unresolvable
dynamic import, an undeclared package, another language entirely).
Under-drawing is always preferred to asserting a false dependency.
"""

from __future__ import annotations

import ast
import io
import os
import re
import sys
import tokenize
from pathlib import Path, PurePosixPath
from typing import Any, Union

from .fsutil import MAX_READ_BYTES, is_binary
from .languages import detect_language

StrPath = Union[str, "os.PathLike[str]"]

# --- Hostile source ------------------------------------------------------------
#
# A scanned repository is untrusted and Python's parser is recursive. Measured
# 2026-12-17 on chains 100,000 long such as ``a+a+...``, ``a.b.b...``,
# ``f()()...`` and ``a[0][0]...``: Python 3.9 overflowed the C stack and the
# process died, which no ``except`` can catch; 3.12 and 3.14 raised
# RecursionError. Prefix chains such as ``not not ...`` raised MemoryError on
# both. 10,000 still parsed on 3.9.
#
# So a cheap token pass refuses any expression chained more than this deep
# before it reaches the parser. It is ten times below the depth 3.9 survived and
# far beyond hand-written code, and gives the same answer on every version.
MAX_CHAIN_LENGTH = 1000

# Tokens that chain an expression one level deeper: operators, attribute dots,
# opening brackets of calls and subscripts, and these keywords. A conditional
# expression adds one level per "if". Separators end a chain. Closing brackets,
# colons and assignments add no level, and deep bracket nesting is refused by
# the tokenizer itself.
_CHAINING_KEYWORDS = frozenset({"not", "lambda", "if", "await"})
_CHAIN_BREAKS = frozenset({",", ";"})
_NOT_CHAINING = frozenset(
    {")", "]", "}", ":", "=", ":=", "->", "+=", "-=", "*=", "/=", "//=", "%=", "**=", "@=", "&=", "|=", "^=",
     ">>=", "<<="}
)  # fmt: skip

_parse_python = ast.parse  # module-level, so tests can replace it


def _chains_too_deep(source: str) -> bool:
    """Whether any expression chains more than ``MAX_CHAIN_LENGTH`` deep.

    One linear pass with the standard tokenizer, never the parser. Raises
    whatever the tokenizer raises on text that is not valid Python.
    """
    length = 0
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.NEWLINE or token.string in _CHAIN_BREAKS:
            length = 0
        elif (token.type == tokenize.OP and token.string not in _NOT_CHAINING) or (
            token.type == tokenize.NAME and token.string in _CHAINING_KEYWORDS
        ):
            length += 1
            if length > MAX_CHAIN_LENGTH:
                return True
    return False


# ``sys.stdlib_module_names`` is only available on Python 3.10+. On 3.9 we
# fall back to a hand-maintained, non-exhaustive-but-reasonable set of common
# top-level stdlib module names (per task brief), so "import os" still
# classifies as "external" rather than "unresolved" on the floor Python
# version this tool supports (design D8: stdlib-only, >=3.9).
# fmt: off
_STDLIB_FALLBACK: frozenset = frozenset(
    {
        "os", "sys", "re", "json", "io", "typing", "pathlib", "subprocess",
        "collections", "itertools", "functools", "math", "random", "datetime",
        "time", "logging", "argparse", "unittest", "abc", "enum", "dataclasses",
        "contextlib", "threading", "multiprocessing", "socket", "http",
        "urllib", "xml", "sqlite3", "hashlib", "base64", "textwrap", "shutil",
        "tempfile", "glob", "csv", "configparser", "warnings", "traceback",
        "copy", "pickle", "struct", "string", "ast", "inspect", "importlib",
        "dis", "gc", "weakref", "operator", "queue", "heapq", "bisect",
        "array", "decimal", "fractions", "statistics", "uuid", "secrets",
        "platform", "getpass", "ctypes",
        # Expanded post-M3-review (still non-exhaustive-but-reasonable; a miss
        # here degrades to "unresolved", never a false "resolved" — see
        # _classify_unresolved_or_external / _resolve_from_import_name).
        "asyncio", "concurrent", "email", "gzip", "zipfile", "tarfile",
        "signal", "shlex", "ipaddress", "difflib", "hmac", "ssl",
        "mimetypes", "pdb", "sched", "selectors", "bz2", "lzma", "zlib",
        "codecs", "locale", "gettext", "calendar", "zoneinfo", "numbers",
        "cmath", "graphlib", "reprlib", "pprint", "types", "copyreg",
        "atexit", "faulthandler", "tracemalloc", "site", "sysconfig",
        "venv", "runpy", "trace", "timeit", "doctest", "pkgutil",
        "modulefinder", "zipapp", "wave", "colorsys", "fnmatch",
        "linecache", "tokenize", "keyword", "token", "symtable",
        "py_compile", "compileall", "webbrowser", "cgi", "wsgiref",
        "xmlrpc", "ftplib", "poplib", "imaplib", "smtplib", "telnetlib",
        "uu", "quopri", "html", "unicodedata", "stringprep", "readline",
        "curses", "mmap", "resource", "syslog", "posix",
    }
)
# fmt: on


# Languages that count as "source" for the v1-scope warning below: real
# programming languages with an import/module concept, where a user could
# plausibly expect cross-file dependency edges. Deliberately excludes
# config/doc/build-ish classifications from languages.py (yaml, toml, json,
# markdown, dockerfile, make) so a stray README or config file never
# triggers a false "cross-language resolution out of scope" note -- only
# genuine non-Python *code* does.
_NON_PYTHON_SOURCE_LANGUAGES = frozenset(
    {
        "javascript",
        "go",
        "rust",
        "java",
        "ruby",
        "php",
        "csharp",
        "kotlin",
        "swift",
        "c",
        "cpp",
        "shell",
    }
)

# Emitted at most once per extract_edges call when the scanned file set
# contains non-Python source (see _NON_PYTHON_SOURCE_LANGUAGES): those files
# are never processed for import edges at all in v1 (C4 -- Python-only
# resolved graph), so this makes the omission explicit rather than silent.
_CROSS_LANGUAGE_SCOPE_WARNING = "cross-language import resolution not implemented (python only, v1 scope)"


def _stdlib_module_names() -> frozenset:
    """Return the set of top-level stdlib module names for this interpreter.

    Uses ``sys.stdlib_module_names`` (3.10+) when available; falls back to a
    hand-maintained approximate set on 3.9 (see ``_STDLIB_FALLBACK``).
    """
    names = getattr(sys, "stdlib_module_names", None)
    if names is not None:
        return frozenset(names)
    return _STDLIB_FALLBACK


def _dotted_module_name(relpath: str) -> str:
    """Derive the dotted module name for a ``.py`` path, package-aware.

    ``pkg/a.py`` -> ``"pkg.a"``. ``pkg/__init__.py`` -> ``"pkg"`` (the
    *package's* name, not the literal ``"pkg.__init__"``) since importing a
    package always means importing its ``__init__.py`` under the hood, and
    every other consumer of this map (edge resolution) needs to look packages
    up by their real import name.
    """
    parts = PurePosixPath(relpath).parts  # already POSIX per repo convention
    stem_parts = [*parts[:-1], PurePosixPath(parts[-1]).stem]
    if stem_parts and stem_parts[-1] == "__init__":
        stem_parts = stem_parts[:-1]
    return ".".join(stem_parts)


def _package_dirs(files: list[str]) -> set[str]:
    """The directories in ``files`` that contain an ``__init__.py``.

    Derived purely from the input path list -- no filesystem access, so this
    stays consistent with whatever set the caller actually scanned (including
    a ``--plain-dir`` run or a hand-built file list).
    """
    suffix = "/__init__.py"
    return {relpath[: -len(suffix)] for relpath in files if relpath.endswith(suffix)}


def _stripped_module_name(relpath: str, package_dirs: set[str]) -> str | None:
    """The importable dotted name for ``relpath``, ignoring non-package prefix dirs.

    Walks ``relpath``'s directory prefixes outward-in and stops at the FIRST
    one that is a package directory (contains ``__init__.py``); everything
    before it is import-root scaffolding, not part of any module name.
    ``core/repomapper/scan/inventory.py`` with ``core/repomapper`` a package
    dir and ``core`` not one -> ``"repomapper.scan.inventory"``.

    Returns ``None`` when there is nothing useful to add:

    - no directory on the path is a package dir (a namespace-package layout
      such as ``a/b/c.py``): stripping would have no principled stopping
      point, so nothing is derived and the full-path key stands alone.
    - the first directory segment is already a package dir: nothing gets
      stripped, so the result would just be the full-path key again.
    """
    segments = PurePosixPath(relpath).parts
    for index in range(len(segments) - 1):  # directory prefixes only
        if "/".join(segments[: index + 1]) in package_dirs:
            if index == 0:
                return None  # already rooted at a package; nothing stripped
            return _dotted_module_name("/".join(segments[index:]))
    return None  # namespace-package layout: no package dir anywhere on the path


def build_module_map(files: list[str]) -> dict[str, str]:
    """Map dotted Python module names to their source file, over ``files``.

    Only ``.py`` paths in ``files`` are considered; every other extension is
    silently ignored (this map is Python-only by construction — see the
    module docstring). ``__init__.py`` files are keyed by their *package*
    name (e.g. ``pkg/sub/__init__.py`` -> ``"pkg.sub"``), not a literal
    ``"pkg.sub.__init__"`` key, since that package name is what other code
    actually writes in an ``import``/``from`` statement.

    **Dual keying.** Every file is keyed by the dotted name derived from its
    ENTIRE scan-root-relative path, and, where the two differ, ALSO by its
    real importable name -- the same path with the leading directories above
    its top-level package stripped off. Both keys point at the same file.
    ``core/repomapper/scan/inventory.py`` in this repo is reachable as both
    ``"core.repomapper.scan.inventory"`` and ``"repomapper.scan.inventory"``.

    The stripped form exists because in any repo whose import root sits below
    the scan root (a ``src/`` layout, or this repo's own ``core/``) the
    full-path name is a name that resolves nowhere: real code writes
    ``import repomapper.scan.inventory``. Without it, ``extract_edges``
    cannot resolve a single one of that repo's internal imports (this
    scanner could not resolve its own), and the oracle -- which rebuilds this
    same map to decide which dotted symbols a guide may cite -- hard-fails
    guides for naming modules by the name they are actually imported by.
    The full-path keys are kept unchanged alongside them: they are what a
    caller reading paths straight out of repo-map.json would reach for, and
    dropping them would break resolution for callers that already use them.

    Two rules keep the added keys honest, since a stripped key is a derived
    convenience rather than a literal fact about the file tree:

    - *Namespace guard.* A file with no ``__init__.py`` in ANY directory on
      its path (``a/b/c.py``) gets no stripped key at all. Stripping there
      has no principled stopping point, and the full-path key already serves
      the file.
    - *Collision rule.* A stripped key is added only when it names exactly
      one file: if two files strip to the same key (``src/pkg/__init__.py``
      and ``lib/pkg/__init__.py`` both -> ``"pkg"``), or if the key already
      exists as some OTHER file's full-path key, it is skipped entirely for
      every file involved. First-write-wins would resolve to a real path
      while being a coin flip about which one -- exactly the confident-but-
      wrong edge this scanner must never emit -- so an ambiguous name is
      left unresolvable instead, and the colliding files keep only their
      unambiguous full-path keys.

    The output is a plain ``dict``, but the *mapping itself* — the set of
    key/value pairs — is identical regardless of input order (the collision
    rule is evaluated over all candidates at once, not as files arrive), so
    repeated calls on the same file set are interchangeable for resolution
    purposes.
    """
    module_map: dict[str, str] = {}
    py_files = [relpath for relpath in files if relpath.endswith(".py")]
    for relpath in py_files:
        module_map[_dotted_module_name(relpath)] = relpath

    # Collect every stripped candidate before adding any, so the collision
    # rule below sees all claimants on a name regardless of input order.
    package_dirs = _package_dirs(py_files)
    candidates: dict[str, set[str]] = {}
    for relpath in py_files:
        stripped = _stripped_module_name(relpath, package_dirs)
        if not stripped:
            continue
        candidates.setdefault(stripped, set()).add(relpath)

    for stripped, claimants in candidates.items():
        if len(claimants) > 1:
            continue  # two files claim this name: ambiguous, add neither
        (relpath,) = tuple(claimants)
        existing = module_map.get(stripped)
        if existing is not None and existing != relpath:
            continue  # some other file already owns this name by its full path
        module_map[stripped] = relpath
    return module_map


def _importing_package(relpath: str) -> str:
    """The dotted package that "contains" the module at ``relpath``.

    This is the base a relative import with ``level=1`` resolves against
    (PEP 328: level 1 means "the package containing the current module").
    A package's own ``__init__.py`` *is* that package, so for an
    ``__init__.py`` the containing package is the module's own dotted name
    (no segment stripped); for an ordinary module, it is the dotted name with
    its last segment removed (the module's parent package).
    """
    module_name = _dotted_module_name(relpath)
    if relpath.endswith("/__init__.py") or relpath == "__init__.py":
        return module_name
    if "." not in module_name:
        return ""  # a top-level module has no containing package
    return module_name.rsplit(".", 1)[0]


def _climb_packages(package: str, level: int) -> str | None:
    """Strip ``level - 1`` additional dotted segments from ``package``.

    ``level=1`` is "this module's own containing package" (no further
    climbing — the caller already passed ``_importing_package``'s result).
    ``level=2`` climbs one package higher, ``level=N`` climbs ``N - 1``
    higher. Returns ``None`` (never a guess) if the climb runs past the root
    package — e.g. a level-3 relative import from a top-level module has
    nowhere left to climb to.
    """
    segments = package.split(".") if package else []
    strip = level - 1
    if strip > len(segments):
        return None  # climbed past the root; cannot resolve, must not guess
    remaining = segments[: len(segments) - strip] if strip else segments
    return ".".join(remaining)


def _resolve_dotted(base: str, module_map: dict[str, str]) -> tuple[str | None, bool]:
    """Resolve a fully-dotted module path against ``module_map``.

    Returns ``(to_path, found)``. Used for ``ast.Import`` (exact match only
    — see ``_resolve_import_alias`` for why no parent fallback is applied
    there) and as the "does this exact dotted path exist" building block for
    ``ast.ImportFrom``'s submodule-vs-package resolution.
    """
    path = module_map.get(base)
    return (path, True) if path is not None else (None, False)


# --- Declared-dependency evidence (third_party classification) --------------
#
# An import that resolves to no file in the scanned set is not one thing. A
# package the repository *declares it depends on* is ordinary and expected; a
# specifier nobody can account for is worth a reader's attention. Reporting
# both as ``unresolved`` costs that field its alarm value -- measured on a
# real 142-file scan, 127 of 161 ``unresolved`` edges were declared
# dependencies, so the headline number looked alarming and meant nothing.
#
# The evidence used is the repository's own manifests, which the scanner
# already parses. Matching is deliberately ONE-DIRECTIONAL:
#
#   declared name (normalized) == import top-level segment (normalized)
#       -> third_party, proven from a file in the repo
#   anything else
#       -> unresolved, unchanged
#
# The reverse direction is NOT attempted. `PyYAML` provides the `yaml` import
# name, `python-dateutil` provides `dateutil`, and nothing in a manifest says
# so -- that mapping lives in installed package metadata
# (importlib.metadata.packages_distributions), which this scanner cannot have
# for a target repository it never installs. So an import whose name differs
# from its distribution name stays ``unresolved``: under-classifying costs a
# little precision, while guessing the link would assert an unverified fact,
# which is the failure mode this whole module is built to avoid.

# Manifest ecosystems whose declarations can vouch for a PYTHON import. Edges
# are Python-only (see the module docstring), so an npm or cargo package that
# happens to share a name proves nothing about `import <name>`.
_PYTHON_MANIFEST_ECOSYSTEMS = frozenset({"pypi", "pip"})


def _normalize_dependency_name(name: str) -> str:
    """Fold a name to the form PEP 503 treats as canonical, with ``_``.

    PEP 503 makes runs of ``-``, ``_`` and ``.`` equivalent in distribution
    names; the import form of such a package uses ``_`` (``typing-extensions``
    is imported as ``typing_extensions``), so ``_`` is the target form here
    rather than the spec's ``-``.
    """
    return re.sub(r"[-_.]+", "_", name.strip().lower())


def _third_party_names(manifests: list[dict[str, Any]] | None) -> frozenset:
    """Normalized declared-dependency names from Python manifests only.

    Tolerates the degraded manifest shape ``parse_manifest`` returns for an
    unparseable file (no ``declared_dependencies`` key at all): missing
    evidence simply vouches for nothing, which lands every affected edge back
    on ``unresolved`` -- the safe direction.
    """
    if not manifests:
        return frozenset()
    names = set()
    for manifest in manifests:
        if manifest.get("ecosystem") not in _PYTHON_MANIFEST_ECOSYSTEMS:
            continue
        for dependency in manifest.get("declared_dependencies") or []:
            names.add(_normalize_dependency_name(dependency))
    return frozenset(names)


def _classify_unresolved_or_external(
    top_level: str, stdlib_names: frozenset, third_party_names: frozenset = frozenset()
) -> tuple[str, str]:
    """Classify a dotted specifier that did not resolve in ``module_map``.

    ``top_level`` is the specifier's first dotted segment, which is what
    Python actually looks up on ``sys.path``/stdlib regardless of how many
    further segments follow.

    stdlib is checked first: a repository that declares a dependency
    shadowing a stdlib name does not turn ``import json`` into a third-party
    edge, since the stdlib module is what actually gets imported.
    """
    if top_level in stdlib_names:
        return "external", "high"
    if _normalize_dependency_name(top_level) in third_party_names:
        return "third_party", "high"
    return "unresolved", "high"


def _resolve_import_alias(
    alias_name: str,
    module_map: dict[str, str],
    stdlib_names: frozenset,
    third_party_names: frozenset = frozenset(),
) -> tuple[str | None, str, str]:
    """Resolve a single ``ast.Import`` alias (e.g. ``"pkg.a"`` from ``import pkg.a``).

    Exact match against ``module_map`` only — deliberately **no** fallback to
    a parent package. ``import pkg.a`` is only valid Python if ``pkg.a`` is
    genuinely an importable submodule; if it is not (e.g. ``a`` is merely a
    name defined inside ``pkg/__init__.py``), that statement would fail at
    runtime, and reporting a "resolved to pkg" edge here would assert a
    dependency that is not actually what was imported — the exact
    wrong-but-confident-looking edge this scanner must never produce. This is
    the key asymmetry vs. ``ast.ImportFrom``, where ``from pkg import a`` is
    valid whether ``a`` is a submodule *or* an attribute of ``pkg`` itself.
    """
    to_path, found = _resolve_dotted(alias_name, module_map)
    if found:
        return to_path, "resolved", "high"
    top_level = alias_name.split(".", 1)[0]
    resolution, confidence = _classify_unresolved_or_external(top_level, stdlib_names, third_party_names)
    return None, resolution, confidence


def _resolve_from_import_name(
    base: str,
    name: str,
    module_map: dict[str, str],
    stdlib_names: frozenset,
    third_party_names: frozenset = frozenset(),
) -> tuple[str | None, str, str]:
    """Resolve one imported name from ``from <base> import <name>``.

    Handles the submodule-vs-attribute ambiguity inherent to ``from``
    imports: ``from pkg import a`` is valid Python whether ``a`` is a
    submodule (``pkg/a.py``) *or* just a name defined in ``pkg``'s own
    ``__init__.py`` (a class, function, variable, or re-export) — this cannot
    be distinguished without executing ``pkg/__init__.py``, which this
    scanner deliberately never does (§1 non-goals: not a language server).

    Resolution order (submodule match strictly preferred when it exists,
    since it is the unambiguous case):
      1. Try ``f"{base}.{name}"`` in ``module_map`` (submodule interpretation)
         -> resolved, high confidence: unambiguous, ``name`` really is a
         submodule.
      2. Else try ``base`` itself in ``module_map`` (package/attribute
         interpretation: ``name`` is presumably defined inside ``base``'s own
         file) -> resolved, **low** confidence: the file target is correct
         *if* ``name`` is really defined there, which is not statically
         verified.
      3. Else, if ``base``'s top-level segment is a stdlib module -> external
         (e.g. ``from os import path``).
      4. Else, if it is a declared dependency -> third_party.
      5. Else -> unresolved. Never guessed.

    Steps 4 and 5 keep this function's pre-existing **low** confidence: the
    label answers "what kind of thing is this specifier", the confidence
    answers "how sure are we of the target", and a ``from`` import whose base
    never resolved is exactly as uncertain about its target as it was before
    the manifest told us the package is declared.
    """
    if not base:
        # Climbed past the root (see _climb_packages) or otherwise has no
        # usable base at all -- nothing left to resolve against.
        return None, "unresolved", "low"

    submodule = f"{base}.{name}"
    to_path, found = _resolve_dotted(submodule, module_map)
    if found:
        return to_path, "resolved", "high"

    to_path, found = _resolve_dotted(base, module_map)
    if found:
        return to_path, "resolved", "low"

    top_level = base.split(".", 1)[0]
    if top_level in stdlib_names:
        return None, "external", "high"
    if _normalize_dependency_name(top_level) in third_party_names:
        return None, "third_party", "low"
    return None, "unresolved", "low"


class _EdgeCollector:
    """Walks one module's AST, emitting one edge dict per imported name.

    Iterative, through ``ast.walk``: a recursive visitor overflows Python's
    recursion limit on a tree as deep as ``MAX_CHAIN_LENGTH`` allows.
    """

    def __init__(
        self,
        from_path: str,
        module_map: dict[str, str],
        stdlib_names: frozenset,
        third_party_names: frozenset = frozenset(),
    ) -> None:
        self.from_path = from_path
        self.module_map = module_map
        self.stdlib_names = stdlib_names
        self.third_party_names = third_party_names
        self.own_package = _importing_package(from_path)
        self.edges: list[dict[str, Any]] = []

    def collect(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.visit_Import(node)
            elif isinstance(node, ast.ImportFrom):
                self.visit_ImportFrom(node)

    def _emit(
        self,
        raw_specifier: str,
        to_path: str | None,
        resolution: str,
        confidence: str,
    ) -> None:
        self.edges.append(
            {
                "from_path": self.from_path,
                "to_path": to_path,
                "raw_specifier": raw_specifier,
                "lang": "python",
                "resolution": resolution,
                "confidence": confidence,
            }
        )

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            # alias.name is the specifier exactly as written (e.g. "pkg.a"),
            # unaffected by an "as" clause, so raw_specifier always reflects
            # what was actually imported rather than the local bound name.
            to_path, resolution, confidence = _resolve_import_alias(
                alias.name, self.module_map, self.stdlib_names, self.third_party_names
            )
            self._emit(alias.name, to_path, resolution, confidence)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # ast never includes the leading dots in node.module (e.g. for
        # "from ..other import y", node.module == "other", not "..other"),
        # so the written-form dot prefix is reconstructed from node.level
        # separately. written_base is the statement's target exactly as
        # written -- "" for a plain absolute "from x import y" base "x",
        # ".", "..other", etc. for relative imports -- and is later joined
        # to each imported name with a "." *only* when it ends in an actual
        # module segment, not a bare run of relative dots: "from . import b"
        # -> ".b" (no extra dot), "from .sib import x" -> ".sib.x".
        dot_prefix = "." * node.level  # "" for an absolute import (level 0)
        written_base = f"{dot_prefix}{node.module}" if node.module else dot_prefix

        def raw_specifier_for(name: str) -> str:
            return f"{written_base}.{name}" if node.module else f"{written_base}{name}"

        if node.level and node.level > 0:
            base_package = _climb_packages(self.own_package, node.level)
            if base_package is None:
                # Climbed past the root -- record one unresolved edge per
                # imported name rather than silently dropping them.
                for alias in node.names:
                    self._emit(raw_specifier_for(alias.name), None, "unresolved", "low")
                return
            base = f"{base_package}.{node.module}" if node.module else base_package
        else:
            base = node.module or ""

        for alias in node.names:
            to_path, resolution, confidence = _resolve_from_import_name(
                base,
                alias.name,
                self.module_map,
                self.stdlib_names,
                self.third_party_names,
            )
            self._emit(raw_specifier_for(alias.name), to_path, resolution, confidence)


def _read_source_guarded(root: Path, relpath: str) -> str | None:
    """Read a ``.py`` file's text via the shared binary/size guards.

    Returns ``None`` (never raises) for binary or unreadable files, so the
    caller can skip them the same way ``fsutil`` guards are used elsewhere in
    the scanner (e.g. ``entrypoints.py``).
    """
    abs_path = root / relpath
    if is_binary(abs_path):
        return None
    try:
        with open(abs_path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES)
    except OSError:
        return None
    return raw.decode("utf-8", "replace")


def extract_edges(
    root: StrPath,
    files: list[str],
    module_map: dict[str, str],
    manifests: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Extract Python import edges from ``files``, resolved via ``ast``.

    Only files where :func:`~repomapper.scan.languages.detect_language`
    reports ``"python"`` are parsed (this delegates the "is this a Python
    file" question to the single shared classifier rather than re-deriving a
    ``.py`` check here). Each file is read through the same binary/oversize
    guards as the rest of the scanner and parsed with :func:`ast.parse`; a
    :class:`SyntaxError` on a single file is recorded as a warning and that
    file's edges are skipped — the whole run never aborts because one file in
    a large repo fails to parse (expected messiness, not a crash condition).

    TypeScript has its own optional path (``imports_ts.py``), which states its
    own gaps. Other non-Python source files (JS/Go/Rust/Java/etc. — see
    ``_NON_PYTHON_SOURCE_LANGUAGES``) are never processed for edges at all
    (v1 scope, design §3 C4): resolving their imports would require
    per-language parsers this tool does not have, and a best-effort guess
    would risk exactly the false-edge failure mode this scanner exists to
    prevent. When such files are present in ``files``, a single scope
    warning is appended (once per call, not once per file) rather than
    silently omitting them. Config/doc-ish files (YAML, JSON, TOML, Markdown)
    do not count as "source" for this warning.

    ``manifests`` is the parsed ``manifests[]`` list (as built by
    ``manifests.parse_manifest``), used only as evidence for the
    ``third_party`` classification -- an import that resolves to no scanned
    file but IS a declared dependency of this repository is reported
    ``third_party`` rather than ``unresolved``, so ``unresolved`` keeps its
    meaning of "nobody can account for this". Omitting it is supported and
    simply means nothing can be vouched for; see the
    declared-dependency-evidence section comment for the matching rule and
    its deliberate one-directional limit.

    Returns ``(edges, warnings)``. Edges are sorted by ``(from_path,
    raw_specifier)`` for deterministic output regardless of dict/AST walk
    order. See the module docstring and the ``_resolve_from_import_name`` /
    ``_climb_packages`` docstrings for the exact resolution algorithm.
    """
    root_path = Path(root)
    stdlib_names = _stdlib_module_names()
    third_party_names = _third_party_names(manifests)
    edges: list[dict[str, Any]] = []
    warnings: list[str] = []

    if any(detect_language(f) in _NON_PYTHON_SOURCE_LANGUAGES for f in files):
        # Once per call, not once per file: this is a scope statement about
        # the run as a whole, not a per-file diagnostic.
        warnings.append(_CROSS_LANGUAGE_SCOPE_WARNING)

    for relpath in files:
        if detect_language(relpath) != "python":
            continue  # non-Python files (source or otherwise) are never
            # processed for edges at all in v1 -- see the scope warning above.
        source = _read_source_guarded(root_path, relpath)
        if source is None:
            continue  # binary or unreadable; nothing to parse
        try:
            too_deep = _chains_too_deep(source)
        except (tokenize.TokenError, SyntaxError):
            # Not valid Python; the parser would refuse it too.
            warnings.append(f"{relpath}: syntax error, imports not extracted")
            continue
        if too_deep:
            warnings.append(f"{relpath}: expression nested too deeply to parse safely, imports not extracted")
            continue
        try:
            tree = _parse_python(source, filename=relpath)
        except SyntaxError:
            warnings.append(f"{relpath}: syntax error, imports not extracted")
            continue
        except (ValueError, RecursionError, MemoryError):
            # Null bytes past the binary check (ValueError before 3.12), and the
            # parser's own depth limits on shapes the chain check does not see.
            warnings.append(f"{relpath}: could not be parsed, imports not extracted")
            continue
        collector = _EdgeCollector(relpath, module_map, stdlib_names, third_party_names)
        collector.collect(tree)
        edges.extend(collector.edges)

    edges.sort(key=lambda edge: (edge["from_path"], edge["raw_specifier"]))
    return edges, warnings
