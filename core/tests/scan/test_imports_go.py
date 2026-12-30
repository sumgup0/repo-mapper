"""Go edges inside a whole scan. Requirement numbers (G, AE) refer to
docs/brainstorms/2026-12-26-go-import-edges-requirements.md."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from repomapper.scan.assemble import build_detail, build_map
from repomapper.scan.fsutil import MAX_EDGES_PER_FILE, MAX_READ_BYTES, edges_left_out_warning
from repomapper.scan.imports_go import scan_go

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_repo_map.py"
_MOD = "module example.com/m\n\nrequire github.com/x/y v1.0.0\n"
_SCOPE_WARNING = (
    "cross-language import resolution not implemented: import edges come only from Python and Go, "
    "and from TypeScript and JavaScript when their optional parser runs"
)
_SECTION_WARNING = "a.go: go import section could not be read to its end, imports after that point were left out"


def _write(root, files):
    for relpath, content in files.items():
        path = root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _detail(root, files):
    _write(root, files)
    return build_detail(root, "HEAD", plain_dir=True)


def _go(detail):
    return [edge for edge in detail["import_edges"] if edge["lang"] == "go"]


_STUB_COVERAGE_PREFIX = "TODO and FIXME looked for only after #"


def _warnings(detail):
    # Every scan holding a go.mod carries the stub-coverage line for the .mod extension; it is not about imports.
    return [warning for warning in detail["warnings"] if not warning.startswith(_STUB_COVERAGE_PREFIX)]


def _cli(root, out, *flags):
    args = [sys.executable, str(_SCRIPT), str(root), "--plain-dir", "--out", str(out), *flags]
    subprocess.run(args, check=True, capture_output=True, timeout=60)
    return json.loads(out.read_text(encoding="utf-8"))


def test_a_go_file_gives_one_edge_to_the_package_directory(tmp_path):
    detail = _detail(
        tmp_path,
        {
            "go.mod": _MOD,
            "cmd/app/main.go": 'package main\n\nimport "example.com/m/internal/store"\n',
            "internal/store/store.go": "package store\n",
        },
    )
    assert _go(detail) == [
        {
            "from_path": "cmd/app/main.go",
            "to_path": "internal/store",
            "raw_specifier": "example.com/m/internal/store",
            "lang": "go",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]
    assert _warnings(detail) == []


def test_imports_get_the_four_classifications_and_are_sorted_by_specifier(tmp_path):
    # AE4: cgo and the standard library are external, a required module is
    # third_party, and anything else is unresolved.
    source = 'package a\n\nimport (\n"github.com/other/z"\n"net/http"\n"C"\n"github.com/x/y/sub"\n)\n'
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": source})
    edges = _go(detail)
    assert [(edge["raw_specifier"], edge["resolution"]) for edge in edges] == [
        ("C", "external"),
        ("github.com/other/z", "unresolved"),
        ("github.com/x/y/sub", "third_party"),
        ("net/http", "external"),
    ]
    assert all(edge["to_path"] is None for edge in edges)


def test_imports_quoted_after_the_header_are_not_edges(tmp_path):
    # AE5: only the header is read, so a quoted import in a comment, a string
    # or a broken function after it is never taken for one.
    source = (
        'package a\n\nimport "fmt"\n\n// import "os"\nconst s = "import \\"net\\""\n\nfunc f() { import "strings" }\n'
    )
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": source})
    assert [edge["raw_specifier"] for edge in _go(detail)] == ["fmt"]
    assert _warnings(detail) == []


def test_the_imports_of_a_test_file_are_edges(tmp_path):
    # G1
    detail = _detail(tmp_path, {"go.mod": _MOD, "a_test.go": 'package a\n\nimport "testing"\n'})
    assert [(edge["from_path"], edge["raw_specifier"]) for edge in _go(detail)] == [("a_test.go", "testing")]


def test_an_import_path_with_credentials_is_counted_and_never_written(tmp_path):
    # AE9
    detail = _detail(
        tmp_path, {"go.mod": _MOD, "a.go": 'package a\n\nimport "https://user:zq9hunterpw@example.com/x"\n'}
    )
    assert _go(detail) == []
    assert _warnings(detail) == ["a.go: 1 go import(s) left out because the specifier is not a plain path or name"]
    # An unusual token, because "secret" alone is in the map's own key secrets_redacted.
    assert "zq9hunterpw" not in json.dumps(detail)


def test_an_import_section_that_cannot_be_read_keeps_the_imports_before_the_break(tmp_path):
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": 'package x\nimport (\n"fmt"\n"os'})
    assert [edge["raw_specifier"] for edge in _go(detail)] == ["fmt"]
    assert _warnings(detail) == [_SECTION_WARNING]


def test_an_empty_go_file_gives_no_edge_and_no_warning(tmp_path):
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": ""})
    assert _go(detail) == []
    assert _warnings(detail) == []


def test_a_go_file_over_the_read_limit_keeps_its_header_and_is_reported(tmp_path):
    header = 'package x\nimport "fmt"\n// '
    source = header + "x" * (MAX_READ_BYTES + 1 - len(header))
    assert len(source.encode("utf-8")) == MAX_READ_BYTES + 1
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": source})
    assert [edge["raw_specifier"] for edge in _go(detail)] == ["fmt"]
    assert _warnings(detail) == [_SECTION_WARNING]


def test_a_go_file_keeps_at_most_the_per_file_limit_of_edges(tmp_path):
    specs = "".join(f'"example.com/p{index}"\n' for index in range(MAX_EDGES_PER_FILE + 2))
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": f"package a\n\nimport (\n{specs})\n"})
    assert len(_go(detail)) == MAX_EDGES_PER_FILE
    assert str(edges_left_out_warning("a.go", 2)) in detail["warnings"]
    # The kept edges are the first in source order, not the first after sorting.
    kept = {edge["raw_specifier"] for edge in _go(detail)}
    assert "example.com/p0" in kept
    assert f"example.com/p{MAX_EDGES_PER_FILE}" not in kept
    assert f"example.com/p{MAX_EDGES_PER_FILE + 1}" not in kept


def test_a_binary_go_file_gives_no_edge_and_is_reported_as_unreadable(tmp_path):
    _write(tmp_path, {"go.mod": _MOD})
    (tmp_path / "a.go").write_bytes(b'package a\n\nimport "fmt"\n\x00\n')
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert _go(detail) == []
    assert "a.go: could not be read, go imports not extracted" in _warnings(detail)


def test_a_binary_go_mod_is_unusable_and_its_imports_are_classified_but_not_resolved(tmp_path):
    _write(tmp_path, {"a.go": 'package a\n\nimport (\n"fmt"\n"example.com/m/x"\n)\n'})
    (tmp_path / "go.mod").write_bytes(b"module example.com/m\n\x00\n")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert [(edge["raw_specifier"], edge["resolution"], edge["confidence"]) for edge in _go(detail)] == [
        ("example.com/m/x", "unresolved", "high"),
        ("fmt", "external", "high"),
    ]
    unusable = "go.mod: module path could not be read; go imports under it are classified but not resolved"
    assert unusable in _warnings(detail)


def test_the_go_mod_that_passes_the_per_scan_require_limit_is_the_later_one_in_sorted_order(tmp_path, monkeypatch):
    monkeypatch.setattr("repomapper.scan.imports_go.MAX_DECLARED_NAMES_PER_SCAN", 3)
    requires = "require example.com/d1 v1.0.0\nrequire example.com/d2 v1.0.0\n"
    detail = _detail(
        tmp_path,
        {
            "a/go.mod": f"module example.com/a\n\n{requires}",
            "a/a.go": "package a\n",
            "b/go.mod": f"module example.com/b\n\n{requires}",
            "b/b.go": "package b\n",
        },
    )
    unusable = [warning for warning in _warnings(detail) if "module path could not be read" in warning]
    assert unusable == ["b/go.mod: module path could not be read; go imports under it are classified but not resolved"]


def test_an_import_of_another_module_of_this_repository_is_unresolved_and_counted(tmp_path):
    # AE6
    detail = _detail(
        tmp_path,
        {
            "go.mod": _MOD,
            "tools/go.mod": "module example.com/m/tools\n",
            "tools/gen/g.go": "package gen\n",
            "main.go": 'package main\n\nimport "example.com/m/tools/gen"\n',
        },
    )
    assert [(edge["resolution"], edge["confidence"]) for edge in _go(detail)] == [("unresolved", "low")]
    assert _warnings(detail) == ["go imports left unresolved: 1 naming another module of this repository"]


def test_an_unusable_go_mod_governs_its_files_without_resolving_them(tmp_path):
    # AE7
    detail = _detail(
        tmp_path,
        {
            "go.mod": _MOD,
            "sub/go.mod": "go 1.27\n",
            "sub/a.go": 'package a\n\nimport "example.com/m/internal/store"\n',
            "internal/store/store.go": "package store\n",
        },
    )
    assert [(edge["resolution"], edge["confidence"]) for edge in _go(detail)] == [("unresolved", "high")]
    assert _warnings(detail) == [
        "sub/go.mod: module path could not be read; go imports under it are classified but not resolved"
    ]


def test_a_go_mod_with_too_many_requires_is_not_used(tmp_path):
    # G11
    requires = "".join(f"require example.com/dep{index} v1.0.0\n" for index in range(5001))
    detail = _detail(tmp_path, {"go.mod": f"module example.com/m\n\n{requires}", "a.go": 'package a\n\nimport "fmt"\n'})
    assert (
        "go.mod: module path could not be read; go imports under it are classified but not resolved"
        in detail["warnings"]
    )


def test_a_module_named_like_the_standard_library_leaves_its_own_imports_unresolved(tmp_path):
    # AE8
    detail = _detail(
        tmp_path,
        {"go.mod": "module log\n", "a.go": 'package a\n\nimport "log/sub"\n', "sub/x.go": "package sub\n"},
    )
    assert [(edge["resolution"], edge["confidence"]) for edge in _go(detail)] == [("unresolved", "low")]
    assert _warnings(detail) == [
        "go.mod: module path starts with a standard-library name; imports of its own packages are left unresolved"
    ]


def test_go_files_with_no_go_mod_are_classified_and_counted(tmp_path):
    # Review focus 5: a subdirectory of a module was scanned.
    detail = _detail(
        tmp_path,
        {"a.go": 'package a\n\nimport (\n"fmt"\n"example.com/m/x"\n)\n', "b.go": "package a\n"},
    )
    assert [(edge["raw_specifier"], edge["resolution"], edge["confidence"]) for edge in _go(detail)] == [
        ("example.com/m/x", "unresolved", "high"),
        ("fmt", "external", "high"),
    ]
    assert _warnings(detail) == [
        "2 go file(s) have no go.mod above them; their imports are classified but not resolved"
    ]


def test_a_repository_with_no_go_files_reads_nothing(tmp_path):
    _write(tmp_path, {"a.py": "", "go.mod": "go 1.27\n"})
    assert scan_go(tmp_path, ["a.py", "go.mod"]) == ([], [])


def test_go_no_longer_triggers_the_cross_language_scope_warning(tmp_path):
    # G23
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": "package a\n"})
    assert _warnings(detail) == []


def test_java_still_triggers_the_cross_language_scope_warning(tmp_path):
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": "package a\n", "B.java": "class B {}\n"})
    assert _warnings(detail) == [_SCOPE_WARNING]


def test_a_pruned_map_buckets_a_go_directory_target_by_its_first_segment(tmp_path):
    # AE10: a Go to_path is a directory, so "store" is the store module and not
    # a file at the root.
    _write(
        tmp_path,
        {
            "go.mod": _MOD,
            "cmd/app/main.go": 'package main\n\nimport (\n"example.com/m/store"\n"example.com/m"\n)\n',
            "store/s.go": "package store\n",
            "doc.go": "package m\n",
        },
    )
    built = build_map(tmp_path, "HEAD", max_tokens=1, plain_dir=True)
    edges = built["detail"]["import_edges"]
    assert {"from_module": "cmd", "to_module": "store", "count": 1} in edges
    assert {"from_module": "cmd", "to_module": ".", "count": 1} in edges


def test_the_written_map_says_schema_1_4(tmp_path):
    _write(tmp_path / "repo", {"go.mod": _MOD, "a.go": "package a\n"})
    written = _cli(tmp_path / "repo", tmp_path / "map.json", "--no-accelerators")
    assert written["schema_version"] == "1.4"


def test_the_only_warning_left_out_of_the_comparisons_is_the_stub_coverage_line_for_go_mod(tmp_path):
    detail = _detail(tmp_path, {"go.mod": _MOD, "a.go": ""})
    assert len(detail["warnings"]) == 1
    assert detail["warnings"][0].startswith(_STUB_COVERAGE_PREFIX)
