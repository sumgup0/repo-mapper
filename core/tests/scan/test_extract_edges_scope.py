"""Task 16: non-Python languages are not guessed at (v1 scope guard)."""

from repomapper.scan.edges import scope_warnings
from repomapper.scan.imports_py import build_module_map, extract_edges

# Reworded 2026-12-17 (owner-approved review fix): it used to say "python only"
# even in maps that also hold TypeScript edges.
_SCOPE_WARNING = (
    "cross-language import resolution not implemented: import edges come only from Python and Go, "
    "and from TypeScript and JavaScript when their optional parser runs"
)


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_non_python_source_files_produce_zero_edges_and_one_scope_warning(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "import os\n")
    _write(tmp_path, "app.ts", "import { x } from './other';\n")
    _write(tmp_path, "Main.java", "class Main {}\n")
    files = ["pkg/__init__.py", "pkg/a.py", "app.ts", "Main.java"]
    module_map = build_module_map(files)
    edges, warnings = extract_edges(tmp_path, files, module_map)

    # No edge originates from a non-Python file -- they are not processed at
    # all, not even to produce an "unresolved" placeholder.
    assert all(not e["from_path"].endswith((".ts", ".java")) for e in edges)
    assert any(e["from_path"] == "pkg/a.py" for e in edges)

    assert warnings == []
    scope_notes = [str(w) for w in scope_warnings(files) if "cross-language import resolution" in str(w)]
    assert len(scope_notes) == 1
    assert scope_notes == [_SCOPE_WARNING]


def test_all_python_repo_has_no_scope_warning(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "import os\n")
    files = ["pkg/__init__.py", "pkg/a.py"]
    module_map = build_module_map(files)
    _edges, warnings = extract_edges(tmp_path, files, module_map)
    assert warnings == []
    assert scope_warnings(files) == []


def test_non_source_non_python_files_do_not_trigger_scope_warning(tmp_path):
    # Markdown/YAML/JSON/TOML are not "source" in the sense that matters here
    # -- a stray README or config file must not trigger a false "cross
    # language resolution out of scope" note.
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "import os\n")
    _write(tmp_path, "README.md", "# hello\n")
    _write(tmp_path, "config.yaml", "key: value\n")
    _write(tmp_path, "data.json", "{}\n")
    _write(tmp_path, "pyproject.toml", "[project]\nname='x'\n")
    files = [
        "pkg/__init__.py",
        "pkg/a.py",
        "README.md",
        "config.yaml",
        "data.json",
        "pyproject.toml",
    ]
    module_map = build_module_map(files)
    _edges, warnings = extract_edges(tmp_path, files, module_map)
    assert warnings == []
    assert scope_warnings(files) == []


def test_scope_warning_present_even_when_non_python_files_have_no_imports(tmp_path):
    # The warning is about the *existence* of non-Python source in the
    # scanned set, not about whether we found (or failed to find) any
    # importable structure in it.
    _write(tmp_path, "pkg/a.py", "")
    _write(tmp_path, "util.rs", "fn main() {}\n")
    files = ["pkg/a.py", "util.rs"]
    module_map = build_module_map(files)
    edges, warnings = extract_edges(tmp_path, files, module_map)
    assert edges == []
    assert warnings == []
    assert [str(w) for w in scope_warnings(files)] == [_SCOPE_WARNING]
