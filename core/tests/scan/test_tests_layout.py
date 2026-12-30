from repomapper.scan.manifests import parse_manifest
from repomapper.scan.tests_layout import detect_test_layout, is_test_file


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_detect_test_layout_full_fixture(tmp_path):
    files = [
        "tests/test_foo.py",
        "src/bar_test.go",
        "web/x.spec.ts",
        "web/y.test.js",
        "src/main.py",
        "package.json",
        "requirements.txt",
    ]
    _write(tmp_path, "package.json", '{"devDependencies": {"jest": "^29.0.0"}}')
    _write(tmp_path, "requirements.txt", "pytest==7.0.0\n")
    for relpath in files:
        if relpath not in ("package.json", "requirements.txt"):
            _write(tmp_path, relpath, "// placeholder\n")

    manifests = [
        parse_manifest(tmp_path, "package.json")[0],
        parse_manifest(tmp_path, "requirements.txt")[0],
    ]

    result = detect_test_layout(tmp_path, files, manifests)

    assert result["frameworks"] == sorted(result["frameworks"])
    assert "pytest" in result["frameworks"]
    assert "jest" in result["frameworks"]
    assert "go-test" in result["frameworks"]

    assert result["test_dirs"] == sorted(result["test_dirs"])
    assert "tests" in result["test_dirs"]

    assert result["test_files"] == sorted(result["test_files"])
    assert set(result["test_files"]) == {
        "tests/test_foo.py",
        "src/bar_test.go",
        "web/x.spec.ts",
        "web/y.test.js",
    }
    assert "src/main.py" not in result["test_files"]


def test_test_dir_segment_variants(tmp_path):
    files = [
        "test/a.py",
        "__tests__/b.js",
        "spec/c.rb",
        "src/notatest/d.py",
    ]
    for relpath in files:
        _write(tmp_path, relpath, "content\n")
    result = detect_test_layout(tmp_path, files, [])
    assert "test" in result["test_dirs"]
    assert "__tests__" in result["test_dirs"]
    assert "spec" in result["test_dirs"]
    assert "notatest" not in result["test_dirs"]


def test_is_test_file_patterns():
    assert is_test_file("tests/test_foo.py")
    assert is_test_file("pkg/foo_test.py")
    assert is_test_file("src/bar_test.go")
    assert is_test_file("web/x.spec.ts")
    assert is_test_file("web/y.test.js")
    assert is_test_file("web/z.spec.js")
    assert is_test_file("web/z.test.ts")
    assert not is_test_file("src/main.py")
    assert not is_test_file("src/testing_utils.py")  # not a test_*/​*_test pattern


def test_empty_input_yields_empty_result(tmp_path):
    result = detect_test_layout(tmp_path, [], [])
    assert result == {"frameworks": [], "test_dirs": [], "test_files": []}


def test_python_test_files_without_manifest_evidence_infer_unittest(tmp_path):
    """Filename alone (test_*.py) cannot distinguish pytest from unittest;
    without a declared pytest dependency, attribute to Python's stdlib
    unittest rather than guessing pytest without evidence."""
    files = ["tests/test_foo.py"]
    _write(tmp_path, "tests/test_foo.py", "content\n")
    result = detect_test_layout(tmp_path, files, [])
    assert "go-test" not in result["frameworks"]
    assert "unittest" in result["frameworks"]
    assert "pytest" not in result["frameworks"]


def test_pytest_inferred_from_pyproject_manifest(tmp_path):
    _write(tmp_path, "pyproject.toml", '[project]\ndependencies = ["pytest"]\n')
    manifest, _ = parse_manifest(tmp_path, "pyproject.toml")
    result = detect_test_layout(tmp_path, [], [manifest])
    assert "pytest" in result["frameworks"]


def test_frameworks_deduplicated(tmp_path):
    """Two files both matching the pytest pattern with manifest evidence still
    yield a single "pytest" entry, not one per matching file."""
    _write(tmp_path, "requirements.txt", "pytest==7.0.0\n")
    files = ["tests/test_a.py", "tests/test_b.py", "requirements.txt"]
    _write(tmp_path, "tests/test_a.py", "content\n")
    _write(tmp_path, "tests/test_b.py", "content\n")
    manifest, _ = parse_manifest(tmp_path, "requirements.txt")
    result = detect_test_layout(tmp_path, files, [manifest])
    assert result["frameworks"].count("pytest") == 1


def test_module_extensions_of_node_count_as_test_files():
    assert is_test_file("web/x.test.mjs")
    assert is_test_file("web/x.spec.cjs")
    assert not is_test_file("web/x.mjs")
