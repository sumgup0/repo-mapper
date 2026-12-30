"""Dependency-manifest parsing.

Parses recognized manifest files (``package.json``, ``requirements*.txt``,
``go.mod``, ``pom.xml``, and — from Task 11 — ``pyproject.toml``/``Cargo.toml``)
into a small, uniform shape: ``{path, ecosystem, declared_dependencies,
scripts}``. Declared dependencies are always bare package/module identifiers
(no version specifiers or extras) and sorted for determinism.

Malformed or unrecognized manifests never raise: a manifest that fails to
parse is expected messiness (hand-edited files, generated files, partial
checkouts), so ``parse_manifest`` degrades to an empty-but-valid result and
records why via a ``warnings`` key rather than silently returning something
that looks like a successful parse with no dependencies. Callers that care
can inspect ``warnings``; callers that don't can ignore it.
"""

from __future__ import annotations

import os
import re
import xml.parsers.expat as expat
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Union

from . import toml_manifests
from .fsutil import MAX_READ_BYTES, is_binary
from .gomod import parse_go_mod
from .npm import load_json
from .pep508 import strip_dependency_name
from .plain_text import is_plain_label, redacted_text
from .warning import ScanWarning

StrPath = Union[str, "os.PathLike[str]"]

_REQUIREMENTS_RE = re.compile(r"^requirements[\w.-]*\.txt$")

# A requirements line naming a location rather than a package: a URL
# ("git+https://...", "file:///...") or a local path ("./pkg", "/abs/pkg").
_REQUIREMENT_LOCATION_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|[./])")


class ManifestUnparsable(Exception):
    """A recognized manifest whose text could not be parsed; the message says why."""


# A parser turns a manifest's text into (dependency names, scripts), or raises
# ManifestUnparsable. Only npm has scripts; every other parser returns {}.
_Parser = Callable[[str], tuple[Iterable[str], dict[str, Any]]]


def _record(
    relpath: str, ecosystem: str, names: Iterable[str] = (), scripts: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The one place a manifest record is built."""
    return {
        "path": relpath,
        "ecosystem": ecosystem,
        "declared_dependencies": list(names),
        "scripts": {} if scripts is None else scripts,
    }


def _parse_package_json(text: str) -> tuple[Iterable[str], dict[str, Any]]:
    try:
        data = load_json(text)
    except ValueError:
        raise ManifestUnparsable("could not be parsed as JSON") from None
    if not isinstance(data, dict):
        raise ManifestUnparsable("top level is not an object")
    deps = data.get("dependencies") or {}
    dev_deps = data.get("devDependencies") or {}
    names: set[str] = set()
    if isinstance(deps, dict):
        names.update(deps.keys())
    if isinstance(dev_deps, dict):
        names.update(dev_deps.keys())
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        scripts = {}
    return sorted(names), scripts


def _parse_requirements_txt(text: str) -> tuple[Iterable[str], dict[str, Any]]:
    names = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-"):
            # Editable installs (-e), nested requirement files (-r), and
            # pip option flags (--index-url, etc.) are not dependencies.
            continue
        if _REQUIREMENT_LOCATION_RE.match(line):
            # Its leading letters are a scheme or nothing, never the package's
            # name, and "#egg=" is not trusted to supply one.
            continue
        name = strip_dependency_name(line)
        if name:
            names.append(name)
    return sorted(set(names)), {}


def _parse_go_mod(text: str) -> tuple[Iterable[str], dict[str, Any]]:
    # gomod.py is the one place that parses go.mod; its requires are already
    # sorted and unique.
    return list(parse_go_mod(text).requires), {}


def _parse_pyproject_toml(text: str) -> tuple[Iterable[str], dict[str, Any]]:
    data = toml_manifests.parse_toml(text)
    if data is None:
        raise ManifestUnparsable("could not be parsed as TOML")
    return toml_manifests.pyproject_dependencies(data), {}


def _parse_cargo_toml(text: str) -> tuple[Iterable[str], dict[str, Any]]:
    data = toml_manifests.parse_toml(text)
    if data is None:
        raise ManifestUnparsable("could not be parsed as TOML")
    return toml_manifests.cargo_dependencies(data), {}


def _local_tag(tag: str) -> str:
    """Strip a resolved ``{namespace-uri}tag`` prefix down to the bare tag name."""
    return tag.rsplit("}", 1)[-1]


class _XmlExpansionLimitExceeded(Exception):
    """Raised when parsing produces far more character data than the source text.

    A defense-in-depth backstop against entity-expansion ("billion laughs")
    payloads, independent of expat's own built-in amplification guard (which
    is only present in expat >= 2.6.0 / sufficiently patched CPython
    3.9-3.14 builds). This check works on any expat version because it
    counts bytes actually delivered to our own callback rather than relying
    on the parser's internal allocation tracking. Raising from inside the
    ``CharacterDataHandler`` callback aborts ``parser.Parse()`` immediately
    (expat propagates the exception out of ``Parse()`` rather than
    continuing), so a caller only needs to catch this once around the
    ``Parse()`` call, not poll a flag after each callback.
    """


# Hard ceiling on character data accumulated while parsing a single manifest,
# independent of expat-version-specific protections. Matches fsutil's
# MAX_READ_BYTES so a manifest can never cause more "virtual" content to be
# processed than the largest file we would ever read in full.
_MAX_XML_EXPANDED_BYTES = 2 * 1024 * 1024  # 2 MB, mirrors fsutil.MAX_READ_BYTES


def _extract_pom_dependencies(text: str) -> set:
    """Parse ``<dependency>`` groupId/artifactId pairs from POM XML text.

    Built directly on ``xml.parsers.expat`` (stdlib) rather than
    ``xml.etree.ElementTree.fromstring``, because ``ElementTree`` provides no
    supported, version-stable way to reconfigure its underlying expat parser
    (the ``XMLParser`` object's internal attribute for reaching expat has
    changed across CPython versions and is not part of the public API). A
    manifest is untrusted input in the sense that it comes from a third-party
    repository being scanned, so it needs the same hardening a network-facing
    XML parser would get:

    - External entity references are refused (blocks XXE/SSRF-via-entity):
      ``ExternalEntityRefHandler`` returns 0, which expat treats as "could not
      resolve" and raises ``ExpatError`` rather than inlining external
      content.
    - Any document with a DOCTYPE is refused: ``StartDoctypeDeclHandler``
      raises ``_XmlExpansionLimitExceeded``. A POM has no use for a DTD, and
      entity references inside attribute values are expanded by expat before
      ``StartElementHandler`` sees them, so they never reach the byte budget
      below.
    - "Billion laughs" expansion bombs in character data are also blocked by
      two independent protections against the character data expat delivers
      to our callback, each sufficient on its own:

      1. **Byte-budget check, done first, before any accumulation.** Every
         ``char_data`` call increments a single running counter by
         ``len(data)`` as its very first action — before the data is stored
         anywhere — and immediately compares it to ``_MAX_XML_EXPANDED_BYTES``.
         Once the cumulative character data delivered during this parse
         exceeds the cap, we raise ``_XmlExpansionLimitExceeded`` right there
         in the callback, which aborts ``parser.Parse()`` on the spot. This
         works on any expat version because it counts bytes actually
         delivered to *our* callback rather than relying on expat's own
         built-in amplification-factor guard (only present in expat >= 2.6.0
         / sufficiently patched CPython 3.9-3.14 builds).
      2. **O(n) accumulation, independent of the byte-budget check.** Expat
         delivers a single logical element's text in many small chunks —
         an expanding entity reference can turn into hundreds of thousands
         of ``char_data`` calls for what looks like one ``<groupId>`` value.
         Naively accumulating those chunks with repeated string
         concatenation (``current[...] += data``) is O(total length) *per
         call*, i.e. O(n^2) overall, so the accumulation cost alone can hang
         the parser well before — or independent of — any byte-budget check
         placed nearby. To avoid that, each currently-open element's chunks
         are collected in a ``list`` (``.append(data)``, O(1) amortized) and
         only joined into a single string once, when that element's end tag
         closes. List-append-then-join is O(n) total regardless of how many
         chunks a value is split into, so even if the byte-budget check in
         (1) were ever bypassed or misconfigured, the accumulation itself
         cannot become quadratic.

    ``namespace_separator="}"`` makes expat itself resolve both default
    (``xmlns=...``) and prefixed (``xmlns:m=...``) namespaces to
    ``{uri}tag`` form, matching ElementTree's convention, so a single
    ``_local_tag`` strip handles namespaced and non-namespaced POMs alike.
    """
    deps: set = set()
    stack: list[str] = []
    # Accumulates character-data chunks for the groupId/artifactId currently
    # open inside a <dependency>, keyed by tag name ("groupId"/"artifactId").
    # Values are lists of chunks, not strings: see protection (2) above.
    current_parts: dict[str, list[str]] = {}
    current: dict[str, str] = {}
    expanded_bytes = 0

    def start_element(name: str, _attrs: dict[str, str]) -> None:
        tag = _local_tag(name)
        stack.append(tag)
        if tag == "dependency":
            current.clear()
            current_parts.clear()

    def end_element(name: str) -> None:
        tag = _local_tag(name)
        if tag in ("groupId", "artifactId") and tag in current_parts:
            # Single O(n) join per element, regardless of how many char_data
            # chunks it was split into while open.
            current[tag] = "".join(current_parts.pop(tag))
        if tag == "dependency":
            group_id = current.get("groupId", "").strip()
            artifact_id = current.get("artifactId", "").strip()
            if group_id and artifact_id:
                deps.add(f"{group_id}:{artifact_id}")
        if stack:
            stack.pop()

    def char_data(data: str) -> None:
        nonlocal expanded_bytes
        # Protection (1): update and check the byte budget before doing any
        # accumulation work at all, so an oversized expansion is caught on
        # the very chunk that crosses the cap rather than after we've
        # already spent time storing it.
        expanded_bytes += len(data.encode("utf-8", "surrogateescape"))
        if expanded_bytes > _MAX_XML_EXPANDED_BYTES:
            raise _XmlExpansionLimitExceeded("character data exceeded expansion limit while parsing XML")
        # Protection (2): append-only accumulation (see docstring); joined
        # once in end_element, never concatenated here.
        if len(stack) >= 2 and stack[-2] == "dependency" and stack[-1] in ("groupId", "artifactId"):
            current_parts.setdefault(stack[-1], []).append(data)

    def refuse_doctype(*_args: object) -> None:
        raise _XmlExpansionLimitExceeded("pom.xml declares a DOCTYPE")

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = char_data
    parser.StartDoctypeDeclHandler = refuse_doctype
    parser.ExternalEntityRefHandler = lambda *args: 0
    parser.EntityDeclHandler = lambda *args: None
    parser.Parse(text, True)
    return deps


def _parse_pom_xml(text: str) -> tuple[Iterable[str], dict[str, Any]]:
    try:
        deps = _extract_pom_dependencies(text)
    except (expat.ExpatError, _XmlExpansionLimitExceeded):
        raise ManifestUnparsable("could not be parsed as XML") from None
    return sorted(deps), {}


# The one place a manifest file name is tied to its ecosystem and parser.
# ``requirements*.txt`` is matched by pattern in ``_manifest_kind``.
_MANIFESTS: dict[str, tuple[str, _Parser]] = {
    "package.json": ("npm", _parse_package_json),
    "go.mod": ("go", _parse_go_mod),
    "pom.xml": ("maven", _parse_pom_xml),
    "pyproject.toml": ("pypi", _parse_pyproject_toml),
    "Cargo.toml": ("cargo", _parse_cargo_toml),
}


def _manifest_kind(relpath: str) -> tuple[str, _Parser] | None:
    """The (ecosystem, parser) for a manifest path, or ``None`` if it is not one."""
    name = Path(relpath).name
    if name in _MANIFESTS:
        return _MANIFESTS[name]
    if _REQUIREMENTS_RE.match(name):
        return "pip", _parse_requirements_txt
    return None


def parse_manifest(root: StrPath, relpath: str) -> tuple[dict[str, Any], list[ScanWarning]]:
    """Parse the manifest at ``root/relpath`` into a uniform dependency record.

    Returns the record ``{"path", "ecosystem", "declared_dependencies",
    "scripts"}`` and the warnings about it. ``declared_dependencies`` is a
    sorted list of bare package/module identifiers (versions and extras
    stripped). ``scripts`` is only populated for ecosystems that have a
    scripts concept (currently npm); otherwise it is ``{}``.

    Unknown or malformed manifests never raise: they return an empty-but-
    valid record (as ``_record`` produces) and a warning explaining
    why, so a caller can tell "no dependencies found" apart from "manifest was
    recognized but unparsable" without a crash either way.
    """
    path = Path(root) / relpath
    kind = _manifest_kind(relpath)
    if kind is None:
        return _record(relpath, "unknown"), []
    ecosystem, parser = kind

    def refused(reason: str) -> tuple[dict[str, Any], list[ScanWarning]]:
        return _record(relpath, ecosystem), [ScanWarning(reason, relpath)]

    # Read first: is_binary also answers True for a path it cannot open, and a
    # missing manifest is "could not read", not "not a text file".
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES + 1)
    except OSError:
        return refused("could not read manifest file")
    if is_binary(path):
        return refused("not a text file, not read")
    if len(raw) > MAX_READ_BYTES:
        return refused("larger than the read limit, not read")
    # One leading byte order mark (Windows editors write it) would otherwise
    # glue itself to the first line and lose that dependency.
    text = raw.decode("utf-8", "replace").removeprefix("\ufeff")

    try:
        names, scripts = parser(text)
    except ManifestUnparsable as problem:
        return refused(str(problem))
    return _admit(relpath, ecosystem, names, scripts)


def _admit(
    relpath: str, ecosystem: str, names: Iterable[str], scripts: dict[str, Any]
) -> tuple[dict[str, Any], list[ScanWarning]]:
    """Keep only the dependency names and scripts that may enter the map.

    Every parser's output passes through here, so the six parsers need no
    checks of their own: names must be plain labels, script commands must be
    one printable line and are stored with recognized secrets redacted. What
    is left out is counted in a per-file warning.
    """
    unique_names = set(names)
    kept_names = sorted(name for name in unique_names if is_plain_label(name))
    dropped_names = len(unique_names) - len(kept_names)

    kept_scripts: dict[str, str] = {}
    for script_name, command in scripts.items():
        text = redacted_text(command) if is_plain_label(script_name) else None
        if text is not None:
            kept_scripts[script_name] = text
    dropped_scripts = len(scripts) - len(kept_scripts)

    notes: list[ScanWarning] = []
    if dropped_names:
        notes.append(ScanWarning("dependency name(s) left out (not plain names)", relpath, count=dropped_names))
    if dropped_scripts:
        notes.append(ScanWarning("script(s) left out (not plain text)", relpath, count=dropped_scripts))
    return _record(relpath, ecosystem, kept_names, kept_scripts), notes


def find_manifests(files: list[str]) -> list[str]:
    """Return the subset of ``files`` that are recognized manifest files.

    Matches exact basenames (``package.json``, ``go.mod``, ``pom.xml``,
    ``pyproject.toml``, ``Cargo.toml``) plus the ``requirements*.txt``
    pattern, at any directory depth. Result is sorted.
    """
    found = []
    for relpath in files:
        if _manifest_kind(relpath) is not None:
            found.append(relpath)
    return sorted(found)
