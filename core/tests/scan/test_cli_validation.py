"""Tests for validation-before-write wiring in ``build_repo_map.py`` (Task 26).

Two testing strategies, per the task brief:

1. **Real subprocess** (matching Task 24's own convention in
   ``test_cli.py``): a normal fixture repo succeeds (exit 0), and the
   written file actually passes ``validate()`` when read back -- proving
   the map that reaches disk really is the kind of map validation is
   supposed to accept, end to end.

2. **Unit-level monkeypatch** of ``validate`` itself, imported in-process as
   ``scripts.build_repo_map`` (the same ``sys.path`` setup
   ``core/tests/conftest.py`` already provides makes ``core/scripts``
   importable as the implicit namespace package ``scripts``, exactly as
   ``repomapper`` is importable without its own top-level package
   installation). This is the "engineer a way to confirm validation
   actually ran" half of the brief: since ``build_map``'s own output should
   always be valid in practice (there's no natural fixture that produces a
   map ``validate()`` rejects), the wiring itself -- "if validate() returns
   errors, print them to stderr, exit 1, don't write" -- is exercised
   directly by forcing ``validate`` to return a fake error list.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import scripts.build_repo_map as build_repo_map_cli
from repomapper.scan.validate import validate

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_repo_map.py"


def _run_git(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _mkrepo(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text("import os\n", encoding="utf-8")

    _run_git(["init", "-q"], tmp_path)
    _run_git(["config", "user.email", "test@example.com"], tmp_path)
    _run_git(["config", "user.name", "Test"], tmp_path)
    _run_git(["add", "pkg/__init__.py", "pkg/a.py"], tmp_path)
    _run_git(["commit", "-q", "-m", "initial"], tmp_path)
    return tmp_path


def _run_cli(args, cwd=None, timeout=30):
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        timeout=timeout,
    )


# --- Real subprocess: normal repo succeeds AND the artifact is valid -------


def test_normal_repo_succeeds_and_written_map_passes_validate(tmp_path):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"
    result = _run_cli([str(root), "--out", str(out_path)])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert out_path.exists()

    data = json.loads(out_path.read_bytes().decode("utf-8"))
    errors = validate(data)
    assert errors == [], f"CLI wrote a map that fails its own validator: {errors}"


def test_normal_repo_with_truncation_also_passes_validate(tmp_path):
    """Same check under forced truncation, to independently confirm the
    written artifact's truncated shape (collapsed import_edges[]/
    manifests[]) also passes -- not just the untruncated common case."""
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"
    result = _run_cli([str(root), "--out", str(out_path), "--max-tokens", "1"])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    data = json.loads(out_path.read_bytes().decode("utf-8"))
    assert data["truncation_applied"] is True

    errors = validate(data)
    assert errors == [], f"CLI wrote a truncated map that fails its own validator: {errors}"


# --- Unit-level: confirm the wiring itself (validate -> errors -> abort) --


def test_main_exits_nonzero_and_does_not_write_when_validate_finds_errors(
    tmp_path, monkeypatch
):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"

    monkeypatch.setattr(
        build_repo_map_cli, "validate", lambda repo_map: ["fake structural error: x is missing"]
    )

    exit_code = build_repo_map_cli.main([str(root), "--out", str(out_path)])

    assert exit_code != 0
    assert not out_path.exists(), "a failing validate() must not leave a file on disk"


def test_main_prints_validation_errors_to_stderr_not_stdout(tmp_path, monkeypatch, capsys):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"

    monkeypatch.setattr(
        build_repo_map_cli,
        "validate",
        lambda repo_map: ["fake structural error: x is missing", "fake error: y is wrong type"],
    )

    exit_code = build_repo_map_cli.main([str(root), "--out", str(out_path)])
    captured = capsys.readouterr()

    assert exit_code != 0
    assert "fake structural error: x is missing" in captured.err
    assert "fake error: y is wrong type" in captured.err
    # Not a raw traceback -- an actionable message, matching the
    # GitInventoryError error-reporting convention.
    assert "Traceback (most recent call last)" not in captured.err
    assert "fake structural error" not in captured.out


def test_main_succeeds_when_validate_returns_no_errors(tmp_path, monkeypatch):
    """Sanity check on the monkeypatch seam itself: patching validate() to
    return [] (as the real one does on a normal repo) must not change the
    successful-write behavior."""
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"

    monkeypatch.setattr(build_repo_map_cli, "validate", lambda repo_map: [])

    exit_code = build_repo_map_cli.main([str(root), "--out", str(out_path)])

    assert exit_code == 0
    assert out_path.exists()


def test_dry_run_never_calls_validate(tmp_path, monkeypatch):
    """--dry-run prints the target path without scanning or writing at all
    (Task 24) -- validate() has nothing to check yet in that mode and must
    not be invoked."""
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"

    calls = []
    monkeypatch.setattr(
        build_repo_map_cli, "validate", lambda repo_map: calls.append(repo_map) or []
    )

    exit_code = build_repo_map_cli.main([str(root), "--out", str(out_path), "--dry-run"])

    assert exit_code == 0
    assert calls == []
