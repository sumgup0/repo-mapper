"""Test-layout detection: test directories, test files, and frameworks.

Identifies which parts of a repository are test code (by directory-name
convention and by filename pattern) and infers which test framework(s) are
in play, combining filename evidence with already-parsed manifest
dependencies (see ``manifests.py``).

``is_test_file`` is the single predicate for "is this a test file" and is
exported so other modules/milestones (e.g. the ``files[].is_test`` field
described in the design doc) can reuse the exact same rule rather than
re-deriving a subtly different one — the M1/M2 review guidance is explicit
that a codebase should not carry two different ideas of what counts as a
test file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Union

StrPath = Union[str, "os.PathLike[str]"]  # noqa: F821

# Directory *segment* names that mark a path as living under a test
# directory, matched at any depth (e.g. "tests/test_foo.py",
# "pkg/tests/x.py", "a/b/__tests__/y.js" all match on "tests"/"__tests__").
_TEST_DIR_SEGMENTS = frozenset({"tests", "test", "__tests__", "spec"})

# Filename patterns recognized as test files, independent of directory.
# - test_*.py / *_test.py: Python (pytest/unittest discovery conventions)
# - *_test.go: Go's built-in testing convention
# - *.spec.ts / *.spec.js: Jasmine/Jest/Mocha "spec" convention
# - *.test.ts / *.test.js: Jest "test" convention
_PY_TEST_FILE_RE = re.compile(r"^(test_.+\.py|.+_test\.py)$")
_GO_TEST_FILE_RE = re.compile(r"^.+_test\.go$")
_JS_TEST_FILE_RE = re.compile(r"^.+\.(spec|test)\.(ts|js|tsx|jsx)$")

# Manifest dependency names that imply a JS test framework.
_JS_FRAMEWORK_DEPS = {
    "jest": "jest",
    "mocha": "mocha",
    "vitest": "vitest",
    "jasmine": "jasmine",
}


def is_test_file(relpath: str) -> bool:
    """Return ``True`` if ``relpath`` matches a recognized test-file pattern.

    Matches Python (``test_*.py``, ``*_test.py``), Go (``*_test.go``), and
    JS/TS (``*.spec.{js,ts,jsx,tsx}``, ``*.test.{js,ts,jsx,tsx}``) naming
    conventions. This is the one predicate for "is this a test file" used
    throughout the scanner; other modules should call this rather than
    re-implementing the pattern set.
    """
    name = Path(relpath).name
    return bool(
        _PY_TEST_FILE_RE.match(name)
        or _GO_TEST_FILE_RE.match(name)
        or _JS_TEST_FILE_RE.match(name)
    )


def is_test_dir_path(relpath: str) -> bool:
    """Return ``True`` if any directory segment of ``relpath`` is a recognized
    test-directory name (``tests``, ``test``, ``__tests__``, ``spec``), at any
    depth.

    This is the directory-convention half of "is this a test path" --
    ``is_test_file`` is the filename-convention half. Exported (rather than
    kept as the private ``_TEST_DIR_SEGMENTS``/``_test_dirs_in`` this module
    already used internally) so other modules needing the same "is this
    under a test directory" predicate -- e.g. stub detection's mock/fake
    exclusion -- call this instead of re-deriving it against the private
    segment set.
    """
    segments = relpath.split("/")[:-1]  # directory segments only, not the filename
    return any(segment in _TEST_DIR_SEGMENTS for segment in segments)


def _test_dirs_in(files: List[str]) -> List[str]:
    """Return the set of recognized test-directory segment names present in ``files``."""
    found = set()
    for relpath in files:
        segments = relpath.split("/")[:-1]  # directory segments only, not the filename
        for segment in segments:
            if segment in _TEST_DIR_SEGMENTS:
                found.add(segment)
    return sorted(found)


def _has_python_test_files(test_files: List[str]) -> bool:
    return any(Path(p).name.endswith(".py") for p in test_files)


def _has_go_test_files(test_files: List[str]) -> bool:
    return any(_GO_TEST_FILE_RE.match(Path(p).name) for p in test_files)


def _pypi_manifests(manifests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [m for m in manifests if m.get("ecosystem") == "pypi" or m.get("ecosystem") == "pip"]


def _declared_deps(manifests: List[Dict[str, Any]]) -> set:
    deps: set = set()
    for manifest in manifests:
        deps.update(manifest.get("declared_dependencies", []))
    return deps


def _infer_frameworks(
    files: List[str], test_files: List[str], manifests: List[Dict[str, Any]]
) -> List[str]:
    frameworks: set = set()
    all_deps = _declared_deps(manifests)

    if _has_go_test_files(test_files):
        # Go's testing package is part of the standard library: presence of
        # *_test.go files alone is sufficient evidence, no manifest needed.
        frameworks.add("go-test")

    for dep_name, framework in _JS_FRAMEWORK_DEPS.items():
        if dep_name in all_deps:
            frameworks.add(framework)

    if _has_python_test_files(test_files):
        pypi_deps = _declared_deps(_pypi_manifests(manifests))
        if "pytest" in pypi_deps or "pytest" in all_deps:
            frameworks.add("pytest")
        else:
            # No declared pytest dependency, but Python test files exist:
            # attribute them to Python's built-in unittest rather than
            # guessing pytest without evidence.
            frameworks.add("unittest")
    elif "pytest" in all_deps:
        # pytest declared as a dependency even without matching test files
        # yet found (e.g. a fresh repo, or tests living outside recognized
        # patterns) is still a real signal that pytest is the intended
        # framework.
        frameworks.add("pytest")

    return sorted(frameworks)


def detect_test_layout(
    root: StrPath, files: List[str], manifests: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Detect test directories, test files, and frameworks across ``files``.

    Args:
        root: Repository root (unused directly today — accepted for
            interface symmetry with the rest of the scan package, and so a
            future revision can read file contents without a signature
            change).
        files: POSIX, root-relative file paths (as from
            :func:`repomapper.scan.inventory.list_files`).
        manifests: Already-parsed manifest records (as from
            :func:`repomapper.scan.manifests.parse_manifest`), used to infer
            frameworks from declared dependencies (e.g. ``jest``, ``pytest``).

    Returns:
        ``{"frameworks": [...], "test_dirs": [...], "test_files": [...]}``,
        each sorted and deduplicated.
    """
    del root  # not needed for the current heuristics; kept for signature symmetry
    test_files = sorted(p for p in files if is_test_file(p))
    test_dirs = _test_dirs_in(files)
    frameworks = _infer_frameworks(files, test_files, manifests)
    return {
        "frameworks": frameworks,
        "test_dirs": test_dirs,
        "test_files": test_files,
    }
