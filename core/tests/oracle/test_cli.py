"""Tests for the ``check_identifiers.py`` CLI entrypoint (Task 34).

Invoked as a real subprocess, never by importing internals -- matching the
convention ``core/tests/scan/test_cli.py`` (Milestone 5) and
``core/tests/render/test_cli.py`` (Milestone 7) established: this is the
actual entry point users and SKILL.md will invoke, so these tests exercise
exactly that surface (argv parsing, exit codes, stdout/stderr framing, and
the written report file's content), not the Python API (``check`` /
``extract_claims``) already covered by ``test_check.py`` / ``test_identifiers.py``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_identifiers.py"


def _run_cli(args, cwd=None, timeout=30):
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        timeout=timeout,
    )


def _write_repo_map(path: Path, files=None, modules=None, ignored_paths=None) -> None:
    repo_map = {
        "schema_version": "1.0",
        "detail": {
            "files": files if files is not None else [{"path": "core/a.py", "lang": "python"}],
            "modules": modules if modules is not None else [],
            "ignored_paths": ignored_paths if ignored_paths is not None else [],
        },
    }
    path.write_text(json.dumps(repo_map), encoding="utf-8")


def test_help_exits_zero_and_shows_usage():
    result = _run_cli(["--help"])
    assert result.returncode == 0
    assert "usage" in result.stdout.lower()


def test_valid_citation_exits_zero_and_writes_ok_report(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    report_path = tmp_path / "coverage-oracle.json"
    result = _run_cli(
        [str(guide_md), str(repo_map_path), "--report", str(report_path)]
    )

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert report_path.exists()

    report = json.loads(report_path.read_bytes().decode("utf-8"))
    assert report["ok"] is True
    assert report["hard_failures"] == []
    assert "soft_flags" in report


def test_fabricated_citation_exits_nonzero_and_reports_failure(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/does_not_exist.py -->\n", encoding="utf-8")

    report_path = tmp_path / "coverage-oracle.json"
    result = _run_cli(
        [str(guide_md), str(repo_map_path), "--report", str(report_path)]
    )

    assert result.returncode != 0
    assert "core/does_not_exist.py" in result.stderr
    # Framing must be unambiguous: these are fabricated/unresolved refs.
    assert (
        "fabricat" in result.stderr.lower() or "unresolved" in result.stderr.lower()
    )

    report = json.loads(report_path.read_bytes().decode("utf-8"))
    assert report["ok"] is False
    assert any("core/does_not_exist.py" in failure for failure in report["hard_failures"])


def test_soft_flags_printed_as_warnings_to_stderr_but_exit_zero(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("The `SomeConcept` is prose.\n", encoding="utf-8")

    report_path = tmp_path / "coverage-oracle.json"
    result = _run_cli(
        [str(guide_md), str(repo_map_path), "--report", str(report_path)]
    )

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert "SomeConcept" in result.stderr

    report = json.loads(report_path.read_bytes().decode("utf-8"))
    assert report["ok"] is True
    assert any("SomeConcept" in flag for flag in report["soft_flags"])


def test_report_json_is_utf8_with_trailing_newline(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    report_path = tmp_path / "coverage-oracle.json"
    result = _run_cli(
        [str(guide_md), str(repo_map_path), "--report", str(report_path)]
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"

    raw = report_path.read_bytes()
    assert raw.endswith(b"\n")
    assert b"\r\n" not in raw
    raw.decode("utf-8")  # decodes cleanly


def test_missing_guide_file_gives_actionable_error(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    missing_md = tmp_path / "does_not_exist.md"
    result = _run_cli([str(missing_md), str(repo_map_path)])

    assert result.returncode != 0
    assert "Traceback (most recent call last)" not in result.stderr


def test_missing_repo_map_file_gives_actionable_error(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    missing_json = tmp_path / "does_not_exist.json"
    result = _run_cli([str(guide_md), str(missing_json)])

    assert result.returncode != 0
    assert "Traceback (most recent call last)" not in result.stderr


def test_malformed_repo_map_json_gives_actionable_error(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    bad_json = tmp_path / "repo-map.json"
    bad_json.write_text("{not valid json", encoding="utf-8")

    result = _run_cli([str(guide_md), str(bad_json)])

    assert result.returncode != 0
    assert "Traceback (most recent call last)" not in result.stderr


def test_report_flag_optional_defaults_somewhere_sensible(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    # No --report flag at all -- must not crash; either it skips writing a
    # report file or picks a sensible default location, but exit code still
    # reflects ok/not-ok correctly.
    result = _run_cli([str(guide_md), str(repo_map_path)])
    assert result.returncode == 0, f"stderr: {result.stderr}"
