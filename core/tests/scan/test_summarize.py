"""Tests for the summary tier + token estimator (Task 22).

``summarize(detail)`` produces the compact tier an agent loads first
(design doc §6); ``estimate_tokens(obj)`` gives a cheap, deterministic
token-budget approximation used by both the summary/detail size comparison
here and the truncation logic in Task 23.
"""

from __future__ import annotations

import json

from repomapper.scan.assemble import build_detail, estimate_tokens, summarize


def _mkrepo_via_subprocess(tmp_path):
    import subprocess

    def _run_git(args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from . import a\n", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text(
        "def f():\n    raise NotImplementedError\n", encoding="utf-8"
    )
    (tmp_path / "pkg" / "b.py").write_text(
        "import os\nimport definitely_not_a_real_package\n\n\ndef g():\n    return os.getcwd()\n",
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        '{"dependencies": {"left-pad": "^1.0.0"}, "scripts": {"build": "tsc"}}',
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        "# Fixture\n\nA small fixture repo used to test summarize().\n" * 5,
        encoding="utf-8",
    )

    _run_git(["init", "-q"])
    _run_git(["config", "user.email", "test@example.com"])
    _run_git(["config", "user.name", "Test"])
    _run_git(["add", "pkg/__init__.py", "pkg/a.py", "pkg/b.py", "package.json", "README.md"])
    _run_git(["commit", "-q", "-m", "initial"])
    return tmp_path


def test_summarize_contains_required_fields(tmp_path):
    root = _mkrepo_via_subprocess(tmp_path)
    detail = build_detail(root, "HEAD")
    summary = summarize(detail)

    assert "modules" in summary
    assert "entrypoints" in summary
    assert "languages" in summary
    assert "edge_counts" in summary
    assert "stub_count" in summary

    assert isinstance(summary["modules"], list)
    assert isinstance(summary["entrypoints"], list)
    assert isinstance(summary["languages"], dict)
    assert isinstance(summary["edge_counts"], dict)
    assert isinstance(summary["stub_count"], int)


def test_summarize_edge_counts_breakdown(tmp_path):
    root = _mkrepo_via_subprocess(tmp_path)
    detail = build_detail(root, "HEAD")
    summary = summarize(detail)
    # edge_counts should break down by resolution so an agent can see
    # resolved/unresolved/external counts without loading import_edges[].
    # The fixture guarantees all three: pkg.a (resolved, imported by
    # pkg/__init__.py), os (external stdlib), and
    # definitely_not_a_real_package (unresolved).
    assert set(summary["edge_counts"]) == {"resolved", "unresolved", "external"}
    total = sum(summary["edge_counts"].values())
    assert total == len(detail["import_edges"])


def test_summarize_stub_count_matches_detail(tmp_path):
    root = _mkrepo_via_subprocess(tmp_path)
    detail = build_detail(root, "HEAD")
    summary = summarize(detail)
    assert summary["stub_count"] == len(detail["stubs"])


def test_summarize_is_much_smaller_than_detail(tmp_path):
    root = _mkrepo_via_subprocess(tmp_path)
    detail = build_detail(root, "HEAD")
    summary = summarize(detail)

    detail_size = len(json.dumps(detail))
    summary_size = len(json.dumps(summary))
    assert summary_size < detail_size


def test_summarize_deterministic(tmp_path):
    root = _mkrepo_via_subprocess(tmp_path)
    detail = build_detail(root, "HEAD")
    first = summarize(detail)
    second = summarize(detail)
    assert first == second


def test_estimate_tokens_matches_documented_formula():
    obj = {"a": 1, "b": [1, 2, 3], "c": "hello world"}
    serialized_len = len(json.dumps(obj))
    assert estimate_tokens(obj) == serialized_len // 4


def test_estimate_tokens_empty_object():
    assert estimate_tokens({}) == len(json.dumps({})) // 4


def test_estimate_tokens_scales_with_size():
    small = {"x": "a" * 10}
    large = {"x": "a" * 1000}
    assert estimate_tokens(large) > estimate_tokens(small)


def test_estimate_tokens_on_list():
    obj = list(range(100))
    assert estimate_tokens(obj) == len(json.dumps(obj)) // 4
