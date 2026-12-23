"""Tests for the ``build_repo_map.py`` CLI entrypoint (Task 24).

Invoked as a real subprocess, never by importing internals -- this is the
actual entry point users and SKILL.md will invoke, so these tests exercise
exactly that surface: argv parsing, exit codes, and stdout/stderr, not the
Python API build_map()/build_detail() already cover.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_help_exits_zero_and_shows_usage():
    result = _run_cli(["--help"])
    assert result.returncode == 0
    assert "usage" in result.stdout.lower()


def test_writes_valid_schema_shaped_repo_map(tmp_path):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"
    result = _run_cli([str(root), "--out", str(out_path)])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert out_path.exists()

    text = out_path.read_bytes().decode("utf-8")
    assert text.endswith("\n")
    data = json.loads(text)

    for key in (
        "schema_version",
        "repo_root",
        "git_ref",
        "generated_at",
        "tool_versions",
        "truncation_applied",
        "pruning_notes",
        "summary",
        "detail",
    ):
        assert key in data, f"missing top-level key: {key}"

    assert data["truncation_applied"] is False
    assert data["pruning_notes"] == []
    assert isinstance(data["tool_versions"], dict)
    assert "python" in data["tool_versions"]
    assert "git" in data["tool_versions"]


def test_default_out_path_uses_artifacts_repo_guide_layout(tmp_path):
    root = _mkrepo(tmp_path)
    result = _run_cli([str(root)], cwd=str(root))
    assert result.returncode == 0, f"stderr: {result.stderr}"

    default_out = root / "artifacts" / "repo-guide"
    matches = list(default_out.glob("*/repo-map.json"))
    assert len(matches) == 1, f"expected one repo-map.json under {default_out}, found {matches}"


def test_dry_run_prints_target_path_without_writing(tmp_path):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"
    result = _run_cli([str(root), "--out", str(out_path), "--dry-run"])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert str(out_path) in result.stdout
    assert not out_path.exists()


def test_non_git_directory_without_plain_dir_gives_actionable_error(tmp_path):
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()
    (plain_dir / "a.py").write_text("x = 1\n", encoding="utf-8")

    result = _run_cli([str(plain_dir)])

    assert result.returncode != 0
    # Must not be a raw Python traceback -- an actionable message instead.
    assert "Traceback (most recent call last)" not in result.stderr
    assert "--plain-dir" in result.stderr


def test_plain_dir_flag_succeeds_on_non_git_directory(tmp_path):
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()
    (plain_dir / "a.py").write_text("x = 1\n", encoding="utf-8")
    out_path = tmp_path / "out" / "repo-map.json"

    result = _run_cli([str(plain_dir), "--out", str(out_path), "--plain-dir"])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert out_path.exists()
    data = json.loads(out_path.read_bytes().decode("utf-8"))
    assert any(f["path"] == "a.py" for f in data["detail"]["files"])


def test_plain_dir_scan_does_not_claim_a_git_version(tmp_path):
    # --plain-dir makes no git calls at all, so recording a real
    # `git --version` string alongside the scan misrepresents what produced
    # it: tool_versions exists to say which tools the OUTPUT depended on.
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()
    (plain_dir / "a.py").write_text("x = 1\n", encoding="utf-8")
    out_path = tmp_path / "out" / "repo-map.json"

    result = _run_cli([str(plain_dir), "--out", str(out_path), "--plain-dir"])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    data = json.loads(out_path.read_bytes().decode("utf-8"))
    assert data["tool_versions"]["git"] == "unused (plain-dir mode)"


def test_git_scan_still_records_the_real_git_version(tmp_path):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"

    result = _run_cli([str(root), "--out", str(out_path)])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    data = json.loads(out_path.read_bytes().decode("utf-8"))
    assert "plain-dir" not in data["tool_versions"]["git"]


def test_max_tokens_flag_forces_truncation(tmp_path):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"
    result = _run_cli([str(root), "--out", str(out_path), "--max-tokens", "1"])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    data = json.loads(out_path.read_bytes().decode("utf-8"))
    assert data["truncation_applied"] is True
    assert len(data["pruning_notes"]) > 0


def test_output_is_utf8_with_unix_newlines(tmp_path):
    root = _mkrepo(tmp_path)
    out_path = tmp_path / "out" / "repo-map.json"
    result = _run_cli([str(root), "--out", str(out_path)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    raw = out_path.read_bytes()
    assert b"\r\n" not in raw
    # Decodes cleanly as UTF-8 (would raise otherwise).
    raw.decode("utf-8")


def test_missing_git_on_path_gives_an_error_message_not_a_traceback(tmp_path):
    (tmp_path / "repo").mkdir()
    root = _mkrepo(tmp_path / "repo")
    empty = tmp_path / "empty_path"
    empty.mkdir()
    # A copy of the environment keeps SYSTEMROOT, which Python needs to start on Windows.
    env = dict(os.environ)
    for key in [k for k in env if k.upper() == "PATH"]:
        del env[key]
    env["PATH"] = str(empty)

    result = subprocess.run(
        [sys.executable, str(_SCRIPT), str(root), "--out", str(tmp_path / "out" / "repo-map.json")],
        cwd=str(root),
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )

    assert result.returncode != 0
    assert "Traceback" not in result.stderr
    assert result.stderr.startswith("error: git could not be run")
    # The directory IS a git repository; the message must not blame it.
    assert "does not look like a git repository" not in result.stderr
    assert "--plain-dir" in result.stderr


# --- Scan roots that are not directories, unsafe output paths ---------------


def _assert_one_error_line(result):
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1, f"stderr: {result.stderr}"
    assert lines[0].startswith("error:")
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("kind", ["missing", "file"])
@pytest.mark.parametrize("flags", [[], ["--plain-dir"], ["--dry-run"], ["--plain-dir", "--dry-run"]])
def test_a_scan_root_that_is_not_a_directory_exits_one_and_writes_nothing(tmp_path, kind, flags):
    work = tmp_path / "work"
    work.mkdir()
    root = tmp_path / "root"
    if kind == "file":
        root.write_text("x = 1\n", encoding="utf-8")

    result = _run_cli([str(root), *flags], cwd=str(work))

    assert result.returncode == 1
    _assert_one_error_line(result)
    assert "is not a directory" in result.stderr
    assert result.stdout == ""
    assert list(work.iterdir()) == []


def test_out_naming_an_existing_directory_exits_one_with_one_error_line(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    result = _run_cli([str(root), "--plain-dir", "--out", str(out_dir)])

    assert result.returncode == 1
    _assert_one_error_line(result)


@pytest.mark.parametrize("ref", ["release:1", "../../x", "a\\b", ".."])
def test_default_out_path_keeps_an_unsafe_ref_inside_one_run_directory(tmp_path, ref):
    root = tmp_path / "root"
    root.mkdir()

    result = _run_cli([str(root), "--plain-dir", "--dry-run", "--ref", ref], cwd=str(tmp_path))

    assert result.returncode == 0, f"stderr: {result.stderr}"
    parts = Path(result.stdout.strip()).parts
    assert len(parts) == 4, parts
    assert parts[0] == "artifacts"
    assert parts[1] == "repo-guide"
    assert parts[3] == "repo-map.json"
    assert parts[2] not in ("", ".", "..")
    for character in ":/\\":
        assert character not in parts[2]


def test_an_unsafe_ref_is_still_recorded_in_the_map_exactly_as_given(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    out_path = tmp_path / "repo-map.json"

    result = _run_cli([str(root), "--plain-dir", "--ref", "release:1", "--out", str(out_path)])

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert json.loads(out_path.read_bytes().decode("utf-8"))["git_ref"] == "release:1"
