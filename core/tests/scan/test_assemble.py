"""Tests for the Milestone 5 orchestration layer: build_detail (Task 21).

build_detail wires together every M1-M4 scanner module into the full
"detail" tier of repo-map.json (design doc §6). These tests exercise it on a
small, real temp-git-repo fixture (mirroring the fixture style used
throughout core/tests/scan/*) covering a couple of Python files with an
import edge, a package.json manifest, a .env sensitive file, and a stub
marker -- enough to touch every M1-M4 module build_detail calls into.
"""

from __future__ import annotations

import subprocess

from repomapper.scan import assemble, stubs
from repomapper.scan.assemble import _collapse_repeated_warnings, build_detail
from repomapper.scan.inventory import NO_TRACKED_WARNING
from repomapper.scan.warning import ScanWarning


def _run_git(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _mkrepo(tmp_path):
    """A small fixture repo touching every M1-M4 module build_detail calls.

    - pkg/__init__.py, pkg/a.py: a resolved Python import edge (pkg.a is
      imported from pkg/__init__.py) so import_edges[] is non-empty.
    - pkg/a.py also contains a `raise NotImplementedError` so stubs[] is
      non-empty.
    - package.json: a manifest so manifests[] is non-empty.
    - .env: a sensitive config file so config_files[] and secrets_redacted
      are non-empty.
    - tests/test_a.py: a test file so tests{} reflects a non-trivial layout.
    """
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from . import a\n", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text(
        "def unfinished():\n    raise NotImplementedError\n",
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        '{"dependencies": {"left-pad": "^1.0.0"}, "scripts": {"build": "tsc"}}',
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text(
        "DB_HOST=localhost\nDB_PASSWORD=hunter2-super-secret-value\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    _run_git(["init", "-q"], tmp_path)
    _run_git(["config", "user.email", "test@example.com"], tmp_path)
    _run_git(["config", "user.name", "Test"], tmp_path)
    _run_git(
        [
            "add",
            "pkg/__init__.py",
            "pkg/a.py",
            "package.json",
            ".env",
            "tests/test_a.py",
        ],
        tmp_path,
    )
    _run_git(["commit", "-q", "-m", "initial"], tmp_path)
    return tmp_path


def test_build_detail_has_all_schema_keys_with_correct_types(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")

    expected_list_keys = [
        "files",
        "entrypoints",
        "manifests",
        "config_files",
        "import_edges",
        "modules",
        "stubs",
        "ignored_paths",
        "warnings",
    ]
    for key in expected_list_keys:
        assert key in detail, f"missing key: {key}"
        assert isinstance(detail[key], list), f"{key} should be a list"

    expected_dict_keys = ["languages", "tests", "secrets_redacted"]
    for key in expected_dict_keys:
        assert key in detail, f"missing key: {key}"
        assert isinstance(detail[key], dict), f"{key} should be a dict"


def test_build_detail_files_nonempty_and_populated(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    paths = {f["path"] for f in detail["files"]}
    assert paths == {
        "pkg/__init__.py",
        "pkg/a.py",
        "package.json",
        ".env",
        "tests/test_a.py",
    }


def test_build_detail_import_edges_resolved(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    resolved = [e for e in detail["import_edges"] if e["resolution"] == "resolved"]
    assert any(e["from_path"] == "pkg/__init__.py" and e["to_path"] == "pkg/a.py" for e in resolved)


def test_build_detail_manifests_populated(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert len(detail["manifests"]) == 1
    assert detail["manifests"][0]["path"] == "package.json"
    assert detail["manifests"][0]["ecosystem"] == "npm"


def test_build_detail_stubs_found(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert any(s["path"] == "pkg/a.py" and s["marker"] == "NotImplementedError" for s in detail["stubs"])


def test_build_detail_secrets_redacted_populated(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert detail["secrets_redacted"]["count"] >= 1
    assert isinstance(detail["secrets_redacted"]["by_type"], dict)


def test_build_detail_config_files_is_list_of_path_kind_dicts(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert isinstance(detail["config_files"], list)
    assert len(detail["config_files"]) == 1
    entry = detail["config_files"][0]
    assert entry["path"] == ".env"
    assert entry["kind"] == "env"
    assert "path" in entry and "kind" in entry


def test_build_detail_config_files_no_secret_values_leak(tmp_path):
    import json

    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    serialized = json.dumps(detail)
    assert "hunter2" not in serialized


def test_build_detail_tests_layout_populated(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert "tests/test_a.py" in detail["tests"]["test_files"]
    assert "tests" in detail["tests"]["test_dirs"]


def test_build_detail_warnings_is_flat_list_of_strings(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert isinstance(detail["warnings"], list)
    for item in detail["warnings"]:
        assert isinstance(item, str), f"warnings entry is not a flat string: {item!r}"


def test_build_detail_modules_grouped_and_nonempty(tmp_path):
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    assert len(detail["modules"]) > 0
    for module in detail["modules"]:
        assert set(module) == {"name", "file_count"}
        assert isinstance(module["file_count"], int)


def test_build_detail_modules_count_files_without_repeating_their_paths(tmp_path):
    """Trial on a 4,259-file monorepo (2026-12-18): listing every path in
    modules[] repeated files[] in both tiers, about 101k tokens each, so the
    summary tier alone used most of the default budget."""
    root = _mkrepo(tmp_path)
    detail = build_detail(root, "HEAD")
    by_name = {module["name"]: module["file_count"] for module in detail["modules"]}
    assert sum(by_name.values()) == len(detail["files"])
    assert by_name["pkg"] == sum(1 for f in detail["files"] if f["path"].startswith("pkg/"))
    assert [module["name"] for module in detail["modules"]] == sorted(by_name)


def test_build_detail_lists_are_sorted_deterministically(tmp_path):
    root = _mkrepo(tmp_path)
    first = build_detail(root, "HEAD")
    second = build_detail(root, "HEAD")
    assert first == second
    assert [f["path"] for f in first["files"]] == sorted(f["path"] for f in first["files"])
    assert [m["path"] for m in first["manifests"]] == sorted(m["path"] for m in first["manifests"])
    assert [c["path"] for c in first["config_files"]] == sorted(c["path"] for c in first["config_files"])


def test_build_detail_git_inventory_error_propagates(tmp_path):
    """A non-git directory raises GitInventoryError -- build_detail does not
    swallow it; that's the CLI's (Task 24) job, not this function's."""
    import pytest
    from repomapper.scan.inventory import GitInventoryError

    with pytest.raises(GitInventoryError):
        build_detail(tmp_path, "HEAD")


def test_build_detail_plain_dir_true_succeeds_on_non_git_directory(tmp_path):
    """plain_dir=True forwards to inventory.list_files and makes no git
    calls, so a directory that is not a git repo at all still scans
    successfully (this is the seam Task 24's --plain-dir flag needs)."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert any(f["path"] == "a.py" for f in detail["files"])


def test_build_detail_plain_dir_false_is_the_default(tmp_path):
    """The default (plain_dir omitted) still raises GitInventoryError on a
    non-git directory -- plain_dir=True must be requested explicitly, never
    silently inferred."""
    import pytest
    from repomapper.scan.inventory import GitInventoryError

    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(GitInventoryError):
        build_detail(tmp_path, "HEAD")


def test_config_keys_that_are_not_plain_labels_never_reach_config_files(tmp_path):
    # Joined at run time so secret scanners watching this repository do not report it.
    fake_token = "ghs" + "_" + "a1B2" * 9
    long_key = "K" * 201
    (tmp_path / ".env").write_text(f"DB_HOST=localhost\n{long_key}=1\n{fake_token}=1\n", encoding="utf-8")

    detail = build_detail(tmp_path, "HEAD", plain_dir=True)

    assert detail["config_files"] == [{"path": ".env", "kind": "env", "keys": ["DB_HOST"]}]


def test_a_config_file_whose_keys_are_all_refused_keeps_an_empty_key_list(tmp_path):
    (tmp_path / ".env").write_text(f"{'K' * 201}=1\n", encoding="utf-8")

    detail = build_detail(tmp_path, "HEAD", plain_dir=True)

    assert detail["config_files"] == [{"path": ".env", "kind": "env", "keys": []}]


def _broken_python_files(root, count):
    for index in range(count):
        (root / f"broken{index:02}.py").write_text("x = (\n", encoding="utf-8")


def test_up_to_twenty_files_with_the_same_warning_are_each_named(tmp_path):
    _broken_python_files(tmp_path, 20)
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert detail["warnings"] == [f"broken{index:02}.py: syntax error, imports not extracted" for index in range(20)]


def test_past_twenty_files_with_the_same_warning_three_are_named_and_the_rest_counted(tmp_path):
    _broken_python_files(tmp_path, 25)
    (tmp_path / "other.py").write_text("x = (\n", encoding="utf-8")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert detail["warnings"] == [
        "23 more files: syntax error, imports not extracted",
        "broken00.py: syntax error, imports not extracted",
        "broken01.py: syntax error, imports not extracted",
        "broken02.py: syntax error, imports not extracted",
    ]


def test_collapse_finds_the_path_even_when_it_contains_a_colon():
    # A scanned repository names its own files; Windows cannot create these,
    # so the helper is called directly.
    files = [f"a: {index:02}.py" for index in range(21)]
    warnings = [ScanWarning("syntax error, imports not extracted", path) for path in files]
    assert _collapse_repeated_warnings(warnings) == [
        "18 more files: syntax error, imports not extracted",
        "a: 00.py: syntax error, imports not extracted",
        "a: 01.py: syntax error, imports not extracted",
        "a: 02.py: syntax error, imports not extracted",
    ]


def test_collapse_leaves_warnings_about_the_whole_run_alone():
    run_level = "imports in .mts and .cts files not extracted"
    unknown_path = "not/scanned.py: syntax error, imports not extracted"
    warnings = [ScanWarning(run_level), ScanWarning("syntax error, imports not extracted", "not/scanned.py")]
    assert _collapse_repeated_warnings(warnings) == [run_level, unknown_path]


def test_collapse_takes_the_longest_path_a_warning_starts_with():
    # The path is a field, so a name holding ": " and digits is never cut apart.
    long = "x: " + "9" * 5000 + " d/Cargo.toml"
    warning = f"{long}: could not be read as TOML; left out of the Cargo package graph"
    record = ScanWarning("could not be read as TOML; left out of the Cargo package graph", long)
    assert _collapse_repeated_warnings([record]) == [warning]


def test_a_message_that_starts_with_a_huge_number_is_not_read_as_a_count():
    # Digits inside the message are text, never parsed (Python refuses int() past 4300 digits).
    files = [f"f{index:02}.py" for index in range(21)]
    warnings = [ScanWarning(f"{'9' * 5000} imports left out", path) for path in files]
    assert _collapse_repeated_warnings(warnings) == [
        f"18 more files: {'9' * 5000} imports left out",
        *sorted(str(w) for w in warnings)[:3],
    ]


def test_what_the_inventory_left_out_is_reported_in_the_map_warnings(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    left_out = "2 path(s) left out of the scan: not a regular file inside the scanned directory"
    monkeypatch.setattr(
        assemble, "list_files_checked", lambda root, plain_dir=False: (["a.py"], [ScanWarning(left_out)])
    )

    detail = build_detail(tmp_path, "HEAD", plain_dir=True)

    assert left_out in detail["warnings"]
    assert [f["path"] for f in detail["files"]] == ["a.py"]


def test_a_git_repository_with_nothing_tracked_says_so_in_the_map_warnings(tmp_path):
    _run_git(["init", "-q"], tmp_path)
    (tmp_path / "not_added_yet.py").write_text("x = 1\n", encoding="utf-8")

    detail = build_detail(tmp_path, "HEAD")

    assert detail["files"] == []
    assert NO_TRACKED_WARNING in detail["warnings"]


def test_stub_markers_past_the_per_file_limit_are_counted_in_the_map_warnings(tmp_path, monkeypatch):
    monkeypatch.setattr(stubs, "_MAX_FINDINGS_PER_FILE", 3)
    (tmp_path / "todo.py").write_text("# TODO\n" * 10, encoding="utf-8")

    detail = build_detail(tmp_path, "HEAD", plain_dir=True)

    assert len(detail["stubs"]) == 3
    assert "todo.py: 7 stub marker(s) left out (more than 3 in one file)" in detail["warnings"]


def test_a_sensitive_file_gets_its_kind_whatever_the_case_of_its_name(tmp_path):
    # The redaction step matches these names without regard to case, so the
    # kind must too: each of these used to be listed with kind "unknown".
    for name in (".ENV", "ID_RSA", "conf/.Env.local", "certs/Server.PEM"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("A=1\n", encoding="utf-8")

    detail = build_detail(tmp_path, "HEAD", plain_dir=True)

    assert {entry["path"]: entry["kind"] for entry in detail["config_files"]} == {
        ".ENV": "env",
        "ID_RSA": "ssh_key",
        "certs/Server.PEM": "pem",
        "conf/.Env.local": "env",
    }


def test_a_manifest_warning_names_the_manifest_it_is_about(tmp_path):
    # Two broken manifests of one name used to fold into a single line that
    # named neither: "package.json could not be parsed as JSON".
    for directory in ("a", "b"):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / "package.json").write_text("{", encoding="utf-8")
    (tmp_path / "requirements.txt").write_bytes(b"flask\n\x00")

    warnings = build_detail(tmp_path, "HEAD", plain_dir=True)["warnings"]

    assert [warning for warning in warnings if "package.json" in warning or "requirements.txt" in warning] == [
        "a/package.json: could not be parsed as JSON",
        "b/package.json: could not be parsed as JSON",
        "requirements.txt: not a text file, not read",
    ]
