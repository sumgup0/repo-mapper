from repomapper.scan.imports_py import build_module_map


def test_module_map():
    files = ["pkg/__init__.py", "pkg/a.py", "pkg/sub/__init__.py", "pkg/sub/b.py"]
    mm = build_module_map(files)
    assert mm["pkg.a"] == "pkg/a.py"
    assert mm["pkg.sub"] == "pkg/sub/__init__.py"
    assert mm["pkg.sub.b"] == "pkg/sub/b.py"
    assert mm["pkg"] == "pkg/__init__.py"


def test_module_map_top_level_module():
    files = ["standalone.py"]
    mm = build_module_map(files)
    assert mm["standalone"] == "standalone.py"


def test_module_map_ignores_non_python_files():
    files = ["pkg/__init__.py", "pkg/a.py", "README.md", "pkg/data.json"]
    mm = build_module_map(files)
    assert set(mm) == {"pkg", "pkg.a"}


def test_module_map_deterministic_output():
    files = ["pkg/__init__.py", "pkg/a.py", "pkg/sub/__init__.py", "pkg/sub/b.py"]
    first = build_module_map(files)
    second = build_module_map(list(reversed(files)))
    assert first == second
