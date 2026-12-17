"""Tests for deterministic truncation under a token ceiling (Task 23).

``build_map(root, ref, max_tokens=...)`` is the map-building entry point
this task's brief refers to: it composes build_detail + summarize + the
pruning step into one call so a tiny ``max_tokens`` on a multi-file fixture
can be exercised end to end, exactly as the task brief describes ("call the
map-building entry point with a deliberately tiny max_tokens").
"""

from __future__ import annotations

import subprocess

import pytest
from repomapper.scan.assemble import build_detail, build_map, estimate_tokens, prune, summarize


def _run_git(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _mkrepo(tmp_path, n_files=8):
    """A fixture with several files, so there is real per-file detail to prune."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    added = ["pkg/__init__.py"]
    for i in range(n_files):
        relpath = f"pkg/mod{i}.py"
        (tmp_path / relpath).write_text(
            f"import os\n\n\ndef fn_{i}():\n    return os.getcwd()  # module {i}\n",
            encoding="utf-8",
        )
        added.append(relpath)

    _run_git(["init", "-q"], tmp_path)
    _run_git(["config", "user.email", "test@example.com"], tmp_path)
    _run_git(["config", "user.name", "Test"], tmp_path)
    _run_git(["add", *added], tmp_path)
    _run_git(["commit", "-q", "-m", "initial"], tmp_path)
    return tmp_path


def test_tiny_max_tokens_triggers_truncation(tmp_path):
    root = _mkrepo(tmp_path)
    result = build_map(root, "HEAD", max_tokens=50)

    assert result["truncation_applied"] is True
    assert isinstance(result["pruning_notes"], list)
    assert len(result["pruning_notes"]) > 0
    for note in result["pruning_notes"]:
        assert isinstance(note, str)


def test_tiny_max_tokens_drops_per_file_minutiae(tmp_path):
    root = _mkrepo(tmp_path)
    result = build_map(root, "HEAD", max_tokens=50)

    for file_record in result["detail"]["files"]:
        assert "loc" not in file_record
        assert "size_bytes" not in file_record
        # Structural fields must survive even under aggressive pruning.
        assert "path" in file_record
        assert "lang" in file_record


def test_tiny_max_tokens_keeps_summary_fully_intact(tmp_path):
    root = _mkrepo(tmp_path)
    detail = None
    # Build the unpruned summary independently for comparison.
    from repomapper.scan.assemble import build_detail, summarize

    detail = build_detail(root, "HEAD")
    expected_summary = summarize(detail)

    result = build_map(root, "HEAD", max_tokens=50)
    assert result["summary"] == expected_summary


def test_large_max_tokens_no_truncation(tmp_path):
    root = _mkrepo(tmp_path)
    result = build_map(root, "HEAD", max_tokens=10_000_000)

    assert result["truncation_applied"] is False
    assert result["pruning_notes"] == []
    # Nothing pruned: per-file minutiae survive intact.
    for file_record in result["detail"]["files"]:
        assert "loc" in file_record
        assert "size_bytes" in file_record


def test_pruning_is_deterministic(tmp_path):
    root = _mkrepo(tmp_path)
    first = build_map(root, "HEAD", max_tokens=50)
    second = build_map(root, "HEAD", max_tokens=50)
    assert first == second


def test_slightly_oversized_map_loses_only_edge_and_manifest_detail(tmp_path):
    """truncation_applied=True promises that both arrays are collapsed, so that
    loss is unavoidable once anything is pruned. If it is enough on its own,
    loc/size_bytes and stubs must survive."""
    root = _mkrepo(tmp_path)
    dependencies = ", ".join(f'"dep-{i}": "^1.0.0"' for i in range(30))
    (root / "package.json").write_text(f'{{"dependencies": {{{dependencies}}}}}', encoding="utf-8")
    (root / "pkg" / "todo.py").write_text("# TODO: finish this\n", encoding="utf-8")
    _run_git(["add", "package.json", "pkg/todo.py"], root)
    detail = build_detail(root, "HEAD")
    summary = summarize(detail)
    full_size = estimate_tokens({"summary": summary, "detail": detail})

    pruned, truncation_applied, pruning_notes = prune(detail, summary, max_tokens=full_size - 1)

    assert truncation_applied is True
    assert pruning_notes == [
        "collapsed import_edges[] to per-module edge counts",
        "collapsed manifests[] to path+ecosystem only",
    ]
    assert pruned["import_edges"] == [{"from_module": "pkg", "to_module": "(external)", "count": 8}]
    assert pruned["manifests"] == [{"path": "package.json", "ecosystem": "npm"}]
    assert pruned["files"] == detail["files"]
    assert pruned["stubs"] == detail["stubs"] != []


def test_loc_and_size_bytes_are_dropped_before_stubs(tmp_path):
    root = _mkrepo(tmp_path)
    (root / "pkg" / "todo.py").write_text("# TODO: finish this\n", encoding="utf-8")
    _run_git(["add", "pkg/todo.py"], root)
    detail = build_detail(root, "HEAD")
    summary = summarize(detail)

    # Each ceiling sits just under the previous result, forcing one more step.
    kept = []
    size = estimate_tokens({"summary": summary, "detail": detail})
    for _ in range(3):
        pruned, _applied, _notes = prune(detail, summary, max_tokens=size - 1)
        size = estimate_tokens({"summary": summary, "detail": pruned})
        kept.append(("loc" in pruned["files"][0], "size_bytes" in pruned["files"][0], pruned["stubs"] != []))

    assert kept == [(True, True, True), (False, False, True), (False, False, False)]


@pytest.mark.parametrize(
    ("extra_files", "expected_notes"),
    [
        ({}, ["dropped files[].loc and files[].size_bytes"]),
        (
            {"package.json": '{"dependencies": {"left-pad": "^1.0.0"}}'},
            ["collapsed manifests[] to path+ecosystem only"],
        ),
    ],
    ids=["no edges, no manifests", "no edges"],
)
def test_pruning_notes_list_only_what_was_actually_pruned(tmp_path, extra_files, expected_notes):
    """Guides quote pruning_notes[] verbatim, so a note about an array that was
    empty all along would put a false statement in the trust contract."""
    for name, content in {"a.c": "int a;\n", "b.c": "int b;\n", **extra_files}.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    summary = summarize(detail)
    full_size = estimate_tokens({"summary": summary, "detail": detail})

    _pruned, truncation_applied, pruning_notes = prune(detail, summary, max_tokens=full_size - 1)

    assert truncation_applied is True
    assert pruning_notes == expected_notes


def test_prune_never_touches_summary_directly():
    """Unit-level check on prune() itself: summary is passed through
    unchanged regardless of how aggressively detail is pruned."""
    detail = {
        "files": [
            {
                "path": f"f{i}.py",
                "lang": "python",
                "size_bytes": 100,
                "loc": 10,
                "is_test": False,
                "is_config": False,
                "is_entrypoint": False,
            }
            for i in range(20)
        ],
        "import_edges": [
            {
                "from_path": "a.py",
                "to_path": "b.py",
                "raw_specifier": "b",
                "lang": "python",
                "resolution": "resolved",
                "confidence": "high",
            }
            for _ in range(20)
        ],
        "languages": {"python": {"files": 20, "loc": 200}},
        "modules": [{"name": "pkg", "files": ["f0.py"]}],
        "entrypoints": [],
        "manifests": [],
        "config_files": [],
        "tests": {"frameworks": [], "test_dirs": [], "test_files": []},
        "stubs": [],
        "secrets_redacted": {"count": 0, "by_type": {}},
        "ignored_paths": [],
        "warnings": [],
    }
    summary = {
        "modules": detail["modules"],
        "entrypoints": [],
        "languages": detail["languages"],
        "edge_counts": {"resolved": 20},
        "stub_count": 0,
    }
    original_summary = {
        "modules": [{"name": "pkg", "files": ["f0.py"]}],
        "entrypoints": [],
        "languages": {"python": {"files": 20, "loc": 200}},
        "edge_counts": {"resolved": 20},
        "stub_count": 0,
    }
    _pruned_detail, truncation_applied, pruning_notes = prune(detail, summary, max_tokens=1)
    assert truncation_applied is True
    assert len(pruning_notes) > 0
    # summary itself is never returned/mutated by prune -- confirm the
    # original summary dict this test built is byte-for-byte untouched.
    assert summary == original_summary


def test_prune_collapses_edges_when_over_budget():
    """import_edges[] detail collapses into per-module counts once the map is
    over budget."""
    detail = {
        "files": [
            {
                "path": f"pkg/f{i}.py",
                "lang": "python",
                "size_bytes": 100,
                "loc": 10,
                "is_test": False,
                "is_config": False,
                "is_entrypoint": False,
            }
            for i in range(30)
        ],
        "import_edges": [
            {
                "from_path": f"pkg/f{i}.py",
                "to_path": f"pkg/f{(i + 1) % 30}.py",
                "raw_specifier": f"pkg.f{(i + 1) % 30}",
                "lang": "python",
                "resolution": "resolved",
                "confidence": "high",
            }
            for i in range(30)
        ],
        "languages": {"python": {"files": 30, "loc": 300}},
        "modules": [{"name": "pkg", "files": [f"pkg/f{i}.py" for i in range(30)]}],
        "entrypoints": [],
        "manifests": [],
        "config_files": [],
        "tests": {"frameworks": [], "test_dirs": [], "test_files": []},
        "stubs": [],
        "secrets_redacted": {"count": 0, "by_type": {}},
        "ignored_paths": [],
        "warnings": [],
    }
    summary = {
        "modules": detail["modules"],
        "entrypoints": [],
        "languages": detail["languages"],
        "edge_counts": {"resolved": 30},
        "stub_count": 0,
    }
    # A budget so small that every step runs, the edge collapse included.
    pruned_detail, truncation_applied, _pruning_notes = prune(detail, summary, max_tokens=5)
    assert truncation_applied is True
    # import_edges[] should no longer be the full per-edge list.
    assert "import_edges" not in pruned_detail or len(pruned_detail.get("import_edges", [])) < len(
        detail["import_edges"]
    )
