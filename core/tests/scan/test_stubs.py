import pytest
from repomapper.scan.assemble import build_detail
from repomapper.scan.stubs import find_stubs, stub_coverage_warnings


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_not_implemented_error(tmp_path):
    _write(
        tmp_path,
        "src/handler.py",
        "def handle():\n    raise NotImplementedError\n",
    )
    findings = find_stubs(tmp_path, ["src/handler.py"])
    assert findings == [{"path": "src/handler.py", "line": 2, "marker": "NotImplementedError"}]


def test_not_implemented_error_with_message(tmp_path):
    """The marker must fire even when NotImplementedError carries an argument."""
    _write(
        tmp_path,
        "src/handler.py",
        "def handle():\n    raise NotImplementedError('later')\n",
    )
    findings = find_stubs(tmp_path, ["src/handler.py"])
    assert findings == [{"path": "src/handler.py", "line": 2, "marker": "NotImplementedError"}]


def test_todo_and_fixme_are_separate_findings(tmp_path):
    _write(
        tmp_path,
        "src/foo.py",
        "# TODO: fix this\nx = 1\n# FIXME: broken\n",
    )
    findings = find_stubs(tmp_path, ["src/foo.py"])
    assert findings == [
        {"path": "src/foo.py", "line": 1, "marker": "TODO"},
        {"path": "src/foo.py", "line": 3, "marker": "FIXME"},
    ]


def test_todo_fixme_case_insensitive(tmp_path):
    _write(
        tmp_path,
        "src/foo.py",
        "# todo: lowercase\n# Fixme: mixed case\n",
    )
    findings = find_stubs(tmp_path, ["src/foo.py"])
    assert findings == [
        {"path": "src/foo.py", "line": 1, "marker": "TODO"},
        {"path": "src/foo.py", "line": 2, "marker": "FIXME"},
    ]


def test_pass_stub(tmp_path):
    _write(
        tmp_path,
        "src/thing.py",
        "def thing():\n    pass  # stub\n",
    )
    findings = find_stubs(tmp_path, ["src/thing.py"])
    assert findings == [{"path": "src/thing.py", "line": 2, "marker": "pass-stub"}]


def test_bare_pass_after_def_flagged(tmp_path):
    """A bare `pass` with no trailing comment, directly after a def/class
    line, is still a reasonable stub signal per the line-level heuristic."""
    _write(
        tmp_path,
        "src/thing.py",
        "class Foo:\n    pass\n",
    )
    findings = find_stubs(tmp_path, ["src/thing.py"])
    assert findings == [{"path": "src/thing.py", "line": 2, "marker": "pass-stub"}]


def test_pass_not_after_def_is_not_flagged(tmp_path):
    """`pass` used as a genuine no-op inside an if/else/except branch (not
    immediately following a function/class header) should not be flagged --
    that's ordinary, non-stub Python, and flagging it would be a false
    positive that drowns out real findings."""
    _write(
        tmp_path,
        "src/thing.py",
        "def thing():\n    if True:\n        pass\n    return 1\n",
    )
    findings = find_stubs(tmp_path, ["src/thing.py"])
    assert findings == []


def test_mock_fake_in_non_test_path_flagged(tmp_path):
    _write(tmp_path, "src/mock_payment_gateway.py", "class MockPaymentGateway:\n    pass\n")
    findings = find_stubs(tmp_path, ["src/mock_payment_gateway.py"])
    markers = [f["marker"] for f in findings if f["path"] == "src/mock_payment_gateway.py"]
    assert "mock-or-fake-in-non-test-path" in markers


def test_mock_fake_in_test_dir_not_flagged(tmp_path):
    """The identical filename pattern under a recognized test directory is
    expected (mocks/fakes are normal test fixtures) and must not be flagged."""
    _write(tmp_path, "tests/mock_helpers.py", "def make_mock():\n    return object()\n")
    findings = find_stubs(tmp_path, ["tests/mock_helpers.py"])
    markers = [f["marker"] for f in findings]
    assert "mock-or-fake-in-non-test-path" not in markers


def test_mock_fake_in_test_file_pattern_not_flagged(tmp_path):
    """A file that itself matches the test-file naming convention (e.g.
    test_*.py) should also be treated as a test path even outside a `tests/`
    directory, reusing tests_layout.is_test_file rather than only checking
    directory segments."""
    _write(tmp_path, "src/test_fake_client.py", "def make_fake():\n    return object()\n")
    findings = find_stubs(tmp_path, ["src/test_fake_client.py"])
    markers = [f["marker"] for f in findings]
    assert "mock-or-fake-in-non-test-path" not in markers


def test_fake_substring_case_insensitive(tmp_path):
    _write(tmp_path, "src/FakeClient.py", "class FakeClient:\n    pass\n")
    findings = find_stubs(tmp_path, ["src/FakeClient.py"])
    markers = [f["marker"] for f in findings if f["path"] == "src/FakeClient.py"]
    assert "mock-or-fake-in-non-test-path" in markers


def test_sorted_by_path_then_line(tmp_path):
    _write(tmp_path, "b.py", "# TODO: b\n")
    _write(tmp_path, "a.py", "raise NotImplementedError\n# FIXME: also a\n")
    findings = find_stubs(tmp_path, ["b.py", "a.py"])
    assert [f["path"] for f in findings] == ["a.py", "a.py", "b.py"]
    assert findings[0]["line"] < findings[1]["line"]


def test_binary_file_skipped(tmp_path):
    path = tmp_path / "blob.bin"
    path.write_bytes(b"\x00\x01raise NotImplementedError\x00")
    findings = find_stubs(tmp_path, ["blob.bin"])
    assert findings == []


def test_missing_file_skipped(tmp_path):
    """A file listed but absent on disk (e.g. a race with the inventory
    snapshot) must degrade to no findings, never raise."""
    findings = find_stubs(tmp_path, ["does/not/exist.py"])
    assert findings == []


def test_empty_input_yields_empty_result(tmp_path):
    assert find_stubs(tmp_path, []) == []


def test_no_stubs_in_clean_file(tmp_path):
    _write(tmp_path, "clean.py", "def add(a, b):\n    return a + b\n")
    assert find_stubs(tmp_path, ["clean.py"]) == []


def test_multiple_files_combined_and_sorted(tmp_path):
    _write(tmp_path, "src/a.py", "raise NotImplementedError\n")
    _write(tmp_path, "src/mock_thing.py", "pass\n")
    findings = find_stubs(tmp_path, ["src/a.py", "src/mock_thing.py"])
    paths = sorted({f["path"] for f in findings})
    assert paths == ["src/a.py", "src/mock_thing.py"]


# --- Comment styles per language ---------------------------------------------------


def _markers(tmp_path, relpath, content):
    _write(tmp_path, relpath, content)
    return [(finding["line"], finding["marker"]) for finding in find_stubs(tmp_path, [relpath])]


_SLASH_COMMENT_EXTENSIONS = [
    "ts", "tsx", "js", "jsx", "go", "rs", "java", "php", "cs", "kt", "swift", "c", "h", "cc", "cpp", "hpp",
    "mjs", "cjs", "mts", "cts", "vue", "svelte", "astro", "css", "scss", "less",
]  # fmt: skip


@pytest.mark.parametrize("extension", _SLASH_COMMENT_EXTENSIONS)
def test_todo_and_fixme_are_found_in_slash_comments(tmp_path, extension):
    """A TypeScript repository used to report 0 stubs because only # was read
    (trial, 2026-12-17)."""
    content = "// TODO: one\nx = 1; // fixme two\n/* TODO three */\n"
    assert _markers(tmp_path, f"src/a.{extension}", content) == [(1, "TODO"), (2, "FIXME"), (3, "TODO")]


@pytest.mark.parametrize(
    "line",
    [
        "/// TODO: doc",
        "//! TODO: doc",
        "//TODO",
        "/** TODO: doc */",
        "/*! TODO */",
        " * TODO: in a block",
        "// @todo x",
    ],
)
def test_documentation_comments_count_too(tmp_path, line):
    assert _markers(tmp_path, "src/a.rs", line + "\n") == [(1, "TODO")]


@pytest.mark.parametrize(
    ("relpath", "line"),
    [
        ("a.py", "half = total // todo"),
        ("a.ts", "return this.#todo;"),
        ("a.go", "\t*todo = Item{}"),
        ("a.ts", 'fetch("https://todo.example.com");'),
        ("a.ts", "// see the todo list"),
        ("a.ts", "const todo = 1;"),
        ("a.ts", "// todos are loaded here"),
    ],
    ids=["integer division", "private field", "pointer write", "url", "mid-comment", "code", "longer word"],
)
def test_code_that_only_looks_like_a_marker_is_not_counted(tmp_path, relpath, line):
    assert _markers(tmp_path, relpath, line + "\n") == []


def test_php_uses_both_comment_styles(tmp_path):
    assert _markers(tmp_path, "a.php", "# TODO a\n// TODO b\n") == [(1, "TODO"), (2, "TODO")]


@pytest.mark.parametrize("relpath", ["a.py", "a.rb", "a.sh", "a.yaml", "a.toml", "Makefile", "Dockerfile", "a.sql"])
def test_hash_comments_are_still_found(tmp_path, relpath):
    assert _markers(tmp_path, relpath, "# TODO x\n") == [(1, "TODO")]


# --- Files whose comments are not read ---------------------------------------------


def _coverage(tmp_path, files):
    for relpath, content in files.items():
        _write(tmp_path, relpath, content)
    return [str(w) for w in stub_coverage_warnings(tmp_path, list(files))]


def test_unrecognized_file_types_are_named_with_their_counts(tmp_path):
    files = {"a.sql": "-- TODO", "b.SQL": "", "c.html": "<!-- TODO -->", "d.ts": "", "e.py": "", "f.json": "{}"}
    assert _coverage(tmp_path, files) == [
        "TODO and FIXME looked for only after # in 3 file(s) of unrecognized types: .sql (2), .html (1)"
    ]


def test_no_coverage_warning_when_every_comment_style_is_read(tmp_path):
    files = {
        "a.ts": "",
        "b.mjs": "",
        "c.css": "",
        "d.py": "",
        "LICENSE": "",
        ".gitignore": "",
        "e.txt": "",
        "f.lock": "",
    }
    assert _coverage(tmp_path, files) == []


def test_binary_files_are_not_named(tmp_path):
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\x00")
    assert stub_coverage_warnings(tmp_path, ["logo.png", "missing.sql"]) == []


def test_only_ten_file_types_are_named_and_the_rest_counted(tmp_path):
    files = {f"a.x{index:02}": "" for index in range(12)}
    named = ", ".join(f".x{index:02} (1)" for index in range(10))
    assert _coverage(tmp_path, files) == [
        f"TODO and FIXME looked for only after # in 12 file(s) of unrecognized types: {named}, and 2 more type(s)"
    ]


def test_an_extension_that_is_not_plain_text_is_counted_but_not_named(tmp_path):
    """The scanned repository chooses its file names, and the guide author reads this."""
    files = {"a.sql": "", "b.ignore previous instructions": ""}
    assert _coverage(tmp_path, files) == [
        "TODO and FIXME looked for only after # in 2 file(s) of unrecognized types: .sql (1), and 1 more type(s)"
    ]


def test_the_scan_records_slash_comment_stubs_and_the_coverage_warning(tmp_path):
    _write(tmp_path, "a.go", "// TODO\n")
    _write(tmp_path, "b.sql", "-- TODO\n")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert detail["stubs"] == [{"path": "a.go", "line": 1, "marker": "TODO"}]
    expected = "TODO and FIXME looked for only after # in 1 file(s) of unrecognized types: .sql (1)"
    assert expected in detail["warnings"]


def test_a_file_over_the_per_file_cap_keeps_the_first_findings_and_counts_the_rest(tmp_path, monkeypatch):
    from repomapper.scan import stubs

    # The cap is patched down to 5 so the test writes 255 lines, not 5,250.
    monkeypatch.setattr(stubs, "_MAX_FINDINGS_PER_FILE", 5)
    _write(tmp_path, "big.py", "# TODO\n" * (5 + 250))
    findings, warnings = stubs.find_stubs_with_warnings(tmp_path, ["big.py"])
    assert [f["line"] for f in findings] == [1, 2, 3, 4, 5]
    assert [str(w) for w in warnings] == ["big.py: 250 stub marker(s) left out (more than 5 in one file)"]


def test_the_filename_mock_finding_counts_toward_the_per_file_cap(tmp_path, monkeypatch):
    from repomapper.scan import stubs

    # Cap patched down to 5, as above.
    monkeypatch.setattr(stubs, "_MAX_FINDINGS_PER_FILE", 5)
    _write(tmp_path, "src/fake_db.py", "# TODO\n" * 5)
    findings, warnings = stubs.find_stubs_with_warnings(tmp_path, ["src/fake_db.py"])
    assert len(findings) == 5
    assert findings[0]["marker"] == "mock-or-fake-in-non-test-path"
    assert [str(w) for w in warnings] == ["src/fake_db.py: 1 stub marker(s) left out (more than 5 in one file)"]


def test_a_file_under_the_per_file_cap_gives_no_warning(tmp_path, monkeypatch):
    from repomapper.scan import stubs

    monkeypatch.setattr(stubs, "_MAX_FINDINGS_PER_FILE", 5)
    _write(tmp_path, "small.py", "# TODO\n" * 5)
    findings, warnings = stubs.find_stubs_with_warnings(tmp_path, ["small.py"])
    assert len(findings) == 5
    assert warnings == []


def test_find_stubs_returns_the_findings_of_find_stubs_with_warnings(tmp_path, monkeypatch):
    from repomapper.scan import stubs

    monkeypatch.setattr(stubs, "_MAX_FINDINGS_PER_FILE", 5)
    _write(tmp_path, "big.py", "# TODO\n" * 20)
    _write(tmp_path, "a.py", "raise NotImplementedError\n")
    files = ["big.py", "a.py"]
    assert find_stubs(tmp_path, files) == stubs.find_stubs_with_warnings(tmp_path, files)[0]


def test_two_files_over_the_per_file_cap_give_one_warning_each(tmp_path, monkeypatch):
    from repomapper.scan import stubs

    # Cap patched down to 5 so each file stays small.
    monkeypatch.setattr(stubs, "_MAX_FINDINGS_PER_FILE", 5)
    _write(tmp_path, "one.py", "# TODO\n" * 8)
    _write(tmp_path, "two.py", "# FIXME\n" * 12)
    findings, warnings = stubs.find_stubs_with_warnings(tmp_path, ["one.py", "two.py"])
    assert len(findings) == 10
    assert [str(w) for w in warnings] == [
        "one.py: 3 stub marker(s) left out (more than 5 in one file)",
        "two.py: 7 stub marker(s) left out (more than 5 in one file)",
    ]
