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
from pathlib import Path
from typing import Any, Union

from .fsutil import MAX_READ_BYTES, is_binary
from .npm import load_json
from .plain_text import is_plain_label, redacted_text

StrPath = Union[str, "os.PathLike[str]"]

# Basenames recognized as manifests, mapped to the ecosystem they declare.
# ``requirements*.txt`` and TOML manifests are matched by pattern/suffix
# below rather than by exact basename.
_EXACT_MANIFEST_ECOSYSTEM: dict[str, str] = {
    "package.json": "npm",
    "go.mod": "go",
    "pom.xml": "maven",
    "pyproject.toml": "pypi",
    "Cargo.toml": "cargo",
}

_REQUIREMENTS_RE = re.compile(r"^requirements[\w.-]*\.txt$")

# Strips version specifiers/extras/environment markers from a PEP 508 -style
# dependency entry, e.g. "flask[async]==2.0.1; python_version>='3.8'" ->
# "flask". Shared by requirements.txt (pip) and PEP 621 `dependencies = [...]`
# arrays in pyproject.toml (toml_manifests.py), since both use the same
# name+specifier grammar for a single dependency string.
_PEP508_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
# A requirements line naming a location rather than a package: a URL
# ("git+https://...", "file:///...") or a local path ("./pkg", "/abs/pkg").
_REQUIREMENT_LOCATION_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|[./])")


def _empty_result(relpath: str, ecosystem: str = "unknown") -> dict[str, Any]:
    return {
        "path": relpath,
        "ecosystem": ecosystem,
        "declared_dependencies": [],
        "scripts": {},
    }


def _basename_ecosystem(relpath: str) -> str:
    name = Path(relpath).name
    if name in _EXACT_MANIFEST_ECOSYSTEM:
        return _EXACT_MANIFEST_ECOSYSTEM[name]
    if _REQUIREMENTS_RE.match(name):
        return "pip"
    return "unknown"


def _parse_package_json(text: str, relpath: str) -> dict[str, Any]:
    try:
        data = load_json(text)
    except ValueError:
        result = _empty_result(relpath, "npm")
        result["warnings"] = ["package.json could not be parsed as JSON"]
        return result
    if not isinstance(data, dict):
        result = _empty_result(relpath, "npm")
        result["warnings"] = ["package.json top level is not an object"]
        return result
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
    return {
        "path": relpath,
        "ecosystem": "npm",
        "declared_dependencies": sorted(names),
        "scripts": scripts,
    }


def strip_dependency_name(entry: str) -> str:
    """Extract the bare package/module name from a PEP 508-style entry.

    Handles version specifiers, extras, and environment markers, e.g.
    ``"flask[async]==2.0.1; python_version>='3.8'"`` -> ``"flask"``. Shared
    by requirements.txt parsing here and PEP 621 dependency-array parsing in
    ``toml_manifests.py`` so both use one definition of "bare dependency
    name" rather than two subtly different regexes.
    """
    match = _PEP508_NAME_RE.match(entry)
    return match.group(1) if match else ""


def _parse_requirements_txt(text: str, relpath: str) -> dict[str, Any]:
    names = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-") or line.startswith("--"):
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
    return {
        "path": relpath,
        "ecosystem": "pip",
        "declared_dependencies": sorted(set(names)),
        "scripts": {},
    }


# A directive that opens a block, such as "require (" or "replace(". Matched
# against one comment-stripped line, so it cannot run across the file.
_GO_BLOCK_OPENER_RE = re.compile(r"^([A-Za-z]+)\s*\($")


def _parse_go_mod(text: str, relpath: str) -> dict[str, Any]:
    # Read line by line, as the go.mod grammar is: a file can hold any number
    # of require blocks (go mod tidy writes direct and indirect ones apart),
    # and lines inside replace or exclude blocks also look like
    # "module version" but are not dependencies.
    modules: list[str] = []
    block: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        if block is not None:
            if line.startswith(")"):
                block = None
            elif block == "require":
                fields = line.split()
                if len(fields) >= 2:
                    modules.append(fields[0])
            continue
        opener = _GO_BLOCK_OPENER_RE.match(line)
        if opener:
            block = opener.group(1)
            continue
        fields = line.split()
        if fields[0] == "require" and len(fields) >= 3:
            modules.append(fields[1])
    return {
        "path": relpath,
        "ecosystem": "go",
        "declared_dependencies": sorted(set(modules)),
        "scripts": {},
    }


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


def _parse_pom_xml(text: str, relpath: str) -> dict[str, Any]:
    try:
        deps = _extract_pom_dependencies(text)
    except (expat.ExpatError, _XmlExpansionLimitExceeded):
        result = _empty_result(relpath, "maven")
        result["warnings"] = ["pom.xml could not be parsed as XML"]
        return result
    return {
        "path": relpath,
        "ecosystem": "maven",
        "declared_dependencies": sorted(deps),
        "scripts": {},
    }


def parse_manifest(root: StrPath, relpath: str) -> dict[str, Any]:
    """Parse the manifest at ``root/relpath`` into a uniform dependency record.

    Returns ``{"path", "ecosystem", "declared_dependencies", "scripts"}``.
    ``declared_dependencies`` is a sorted list of bare package/module
    identifiers (versions and extras stripped). ``scripts`` is only
    populated for ecosystems that have a scripts concept (currently npm);
    otherwise it is ``{}``.

    Unknown or malformed manifests never raise: they return an empty-but-
    valid result (as ``_empty_result`` produces) plus a ``warnings`` list
    explaining why, so a caller can tell "no dependencies found" apart from
    "manifest was recognized but unparsable" without a crash either way.
    """
    path = Path(root) / relpath
    ecosystem = _basename_ecosystem(relpath)
    if ecosystem == "unknown":
        return _empty_result(relpath)

    # Read first: is_binary also answers True for a path it cannot open, and a
    # missing manifest is "could not read", not "not a text file".
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES + 1)
    except OSError:
        result = _empty_result(relpath, ecosystem)
        result["warnings"] = ["could not read manifest file"]
        return result
    if is_binary(path):
        result = _empty_result(relpath, ecosystem)
        result["warnings"] = [f"{relpath}: not a text file, not read"]
        return result
    if len(raw) > MAX_READ_BYTES:
        result = _empty_result(relpath, ecosystem)
        result["warnings"] = [f"{relpath}: larger than the read limit, not read"]
        return result
    # One leading byte order mark (Windows editors write it) would otherwise
    # glue itself to the first line and lose that dependency.
    text = raw.decode("utf-8", "replace").removeprefix("\ufeff")

    return _admit(_parse_text(text, relpath, ecosystem), relpath)


def _parse_text(text: str, relpath: str, ecosystem: str) -> dict[str, Any]:
    name = Path(relpath).name
    if name == "package.json":
        return _parse_package_json(text, relpath)
    if _REQUIREMENTS_RE.match(name):
        return _parse_requirements_txt(text, relpath)
    if name == "go.mod":
        return _parse_go_mod(text, relpath)
    if name == "pom.xml":
        return _parse_pom_xml(text, relpath)
    if name == "pyproject.toml":
        from repomapper.scan import toml_manifests

        return toml_manifests.parse_pyproject_toml(text, relpath)
    if name == "Cargo.toml":
        from repomapper.scan import toml_manifests

        return toml_manifests.parse_cargo_toml(text, relpath)

    # Recognized ecosystem but no dedicated parser wired up yet.
    result = _empty_result(relpath, ecosystem)
    result["warnings"] = [f"no parser implemented for {name}"]
    return result


def _admit(result: dict[str, Any], relpath: str) -> dict[str, Any]:
    """Keep only the dependency names and scripts that may enter the map.

    Every parser's output passes through here, so the six parsers need no
    checks of their own: names must be plain labels, script commands must be
    one printable line and are stored with recognized secrets redacted. What
    is left out is counted in a per-file warning.
    """
    names = set(result["declared_dependencies"])
    kept_names = sorted(name for name in names if is_plain_label(name))
    dropped_names = len(names) - len(kept_names)

    kept_scripts: dict[str, str] = {}
    for script_name, command in result["scripts"].items():
        text = redacted_text(command) if is_plain_label(script_name) else None
        if text is not None:
            kept_scripts[script_name] = text
    dropped_scripts = len(result["scripts"]) - len(kept_scripts)

    result["declared_dependencies"] = kept_names
    result["scripts"] = kept_scripts
    notes: list[str] = []
    if dropped_names:
        notes.append(f"{relpath}: {dropped_names} dependency name(s) left out (not plain names)")
    if dropped_scripts:
        notes.append(f"{relpath}: {dropped_scripts} script(s) left out (not plain text)")
    if notes:
        result.setdefault("warnings", []).extend(notes)
    return result


# Manifest basenames/patterns recognized by find_manifests. pyproject.toml and
# Cargo.toml are recognized here even though their full TOML parsing lands in
# Task 11 (toml_manifests) — parse_manifest currently returns a "no parser
# implemented" warning for them until that module exists.
_RECOGNIZED_BASENAMES = frozenset({"package.json", "go.mod", "pom.xml", "pyproject.toml", "Cargo.toml"})


def find_manifests(files: list[str]) -> list[str]:
    """Return the subset of ``files`` that are recognized manifest files.

    Matches exact basenames (``package.json``, ``go.mod``, ``pom.xml``,
    ``pyproject.toml``, ``Cargo.toml``) plus the ``requirements*.txt``
    pattern, at any directory depth. Result is sorted.
    """
    found = []
    for relpath in files:
        name = Path(relpath).name
        if name in _RECOGNIZED_BASENAMES or _REQUIREMENTS_RE.match(name):
            found.append(relpath)
    return sorted(found)
