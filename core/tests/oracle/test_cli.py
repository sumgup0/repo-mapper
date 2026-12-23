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


def _repo_map_dict(files=None, modules=None, ignored_paths=None) -> dict:
    """A minimal but STRUCTURALLY VALID repo-map.json.

    The CLI runs ``repomapper.scan.validate.validate`` before checking
    anything, so these fixtures must carry the whole envelope, not just the
    three ``detail`` keys the oracle itself reads -- a map that only carried
    those is exactly the malformed input the validation gate exists to
    reject.
    """
    return {
        "schema_version": "1.0",
        "repo_root": "/tmp/repo",
        "git_ref": "HEAD",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "tool_versions": {"python": "3.12.0", "git": "git version 2.40.0"},
        "truncation_applied": False,
        "pruning_notes": [],
        "summary": {},
        "detail": {
            "files": files if files is not None else [{"path": "core/a.py", "lang": "python"}],
            "entrypoints": [],
            "manifests": [],
            "config_files": [],
            "import_edges": [],
            "modules": modules if modules is not None else [],
            "stubs": [],
            "ignored_paths": ignored_paths if ignored_paths is not None else [],
            "warnings": [],
            "languages": {},
            "tests": {},
            "secrets_redacted": {},
        },
    }


def _write_repo_map(path: Path, files=None, modules=None, ignored_paths=None) -> None:
    repo_map = _repo_map_dict(files=files, modules=modules, ignored_paths=ignored_paths)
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
    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_path)])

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
    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_path)])

    assert result.returncode != 0
    assert "core/does_not_exist.py" in result.stderr
    # Framing must be unambiguous: these are fabricated/unresolved refs.
    assert "fabricat" in result.stderr.lower() or "unresolved" in result.stderr.lower()

    report = json.loads(report_path.read_bytes().decode("utf-8"))
    assert report["ok"] is False
    assert any("core/does_not_exist.py" in failure for failure in report["hard_failures"])


def test_soft_flags_printed_as_warnings_to_stderr_but_exit_zero(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("The `SomeConcept` is prose.\n", encoding="utf-8")

    report_path = tmp_path / "coverage-oracle.json"
    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_path)])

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
    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_path)])
    assert result.returncode == 0, f"stderr: {result.stderr}"

    raw = report_path.read_bytes()
    assert raw.endswith(b"\n")
    assert b"\r\n" not in raw
    raw.decode("utf-8")  # decodes cleanly


def test_hard_failures_exit_one_not_two(tmp_path):
    # Exit-code contract: 1 means "the guide is wrong", reserved so that 2
    # can mean "the tooling could not run at all".
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/does_not_exist.py -->\n", encoding="utf-8")

    result = _run_cli([str(guide_md), str(repo_map_path)])
    assert result.returncode == 1


def test_missing_guide_file_exits_two_without_traceback(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    missing_md = tmp_path / "does_not_exist.md"
    result = _run_cli([str(missing_md), str(repo_map_path)])

    assert result.returncode == 2
    assert "Traceback (most recent call last)" not in result.stderr


def test_missing_repo_map_file_exits_two_without_traceback(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    missing_json = tmp_path / "does_not_exist.json"
    result = _run_cli([str(guide_md), str(missing_json)])

    assert result.returncode == 2
    assert "Traceback (most recent call last)" not in result.stderr


def test_malformed_repo_map_json_exits_two_without_traceback(tmp_path):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    bad_json = tmp_path / "repo-map.json"
    bad_json.write_text("{not valid json", encoding="utf-8")

    result = _run_cli([str(guide_md), str(bad_json)])

    assert result.returncode == 2
    assert "Traceback (most recent call last)" not in result.stderr


# --- Structurally invalid repo-maps (exit 2, never a misleading verdict) -----
#
# Every row below was an empirically verified failure before the validation
# gate existed: a raw KeyError traceback, or -- worse -- a confident,
# completely wrong verdict on a map the tool never should have accepted.


def _assert_rejected_as_invalid_map(tmp_path, repo_map_json: str):
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")

    repo_map_path = tmp_path / "repo-map.json"
    repo_map_path.write_text(repo_map_json, encoding="utf-8")

    report_path = tmp_path / "coverage-oracle.json"
    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_path)])

    assert result.returncode == 2, f"stderr: {result.stderr}"
    assert "Traceback (most recent call last)" not in result.stderr
    assert "valid repo-map.json" in result.stderr
    assert not report_path.exists(), "no report may be written for an unusable map"
    return result


def test_repo_map_missing_detail_exits_two(tmp_path):
    # Previously: raw KeyError traceback.
    _assert_rejected_as_invalid_map(tmp_path, json.dumps({"schema_version": "1.0"}))


def test_repo_map_with_detail_files_as_dict_exits_two(tmp_path):
    # Previously: no error at all -- iterating a dict yields its KEYS, so
    # every citation was reported fabricated with total confidence.
    repo_map = _repo_map_dict()
    repo_map["detail"]["files"] = {"core/a.py": {"lang": "python"}}
    _assert_rejected_as_invalid_map(tmp_path, json.dumps(repo_map))


def test_repo_map_with_ignored_paths_as_string_exits_two(tmp_path):
    # Previously: frozenset("node_modules") became a set of CHARACTERS,
    # silently downgrading hard failures with single-character path segments.
    repo_map = _repo_map_dict()
    repo_map["detail"]["ignored_paths"] = "node_modules"
    _assert_rejected_as_invalid_map(tmp_path, json.dumps(repo_map))


def test_oracles_own_report_passed_as_repo_map_exits_two(tmp_path):
    # coverage-oracle.json is deposited right next to repo-map.json, so this
    # is a one-character command-line slip away. Previously: KeyError
    # traceback.
    _assert_rejected_as_invalid_map(tmp_path, json.dumps({"hard_failures": [], "soft_flags": [], "ok": True}))


# --- Encoding robustness -----------------------------------------------------


def test_bom_prefixed_guide_is_scanned_not_silently_skipped(tmp_path):
    # A UTF-8 BOM ahead of the first line makes that line unrecognizable to
    # every line-anchored rule -- so a BOM'd guide whose diagram opens the
    # file had its fabricated node labels silently pass with ok=true.
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_text(
        "```mermaid\nflowchart TD\n  A[core/a.py] --> B[pkg.fabricated]\n```\n",
        encoding="utf-8-sig",
    )

    result = _run_cli([str(guide_md), str(repo_map_path)])
    assert result.returncode == 1, f"stderr: {result.stderr}"
    assert "pkg.fabricated" in result.stderr


def test_non_utf8_guide_gives_concise_error_not_traceback(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)

    guide_md = tmp_path / "guide.md"
    guide_md.write_bytes(b"# Title \xff\xfe not utf-8\n")

    result = _run_cli([str(guide_md), str(repo_map_path)])

    assert result.returncode == 2
    assert "Traceback (most recent call last)" not in result.stderr
    assert "could not read" in result.stderr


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


# --- A report that cannot be written is a tooling error ----------------------


def test_report_naming_an_existing_directory_exits_two_with_one_error_line(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/a.py -->\n", encoding="utf-8")
    report_dir = tmp_path / "report"
    report_dir.mkdir()

    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_dir)])

    assert result.returncode == 2
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1, f"stderr: {result.stderr}"
    assert lines[0].startswith("error:")
    assert "Traceback" not in result.stderr


def test_unwritable_report_still_prints_the_findings_before_the_error(tmp_path):
    repo_map_path = tmp_path / "repo-map.json"
    _write_repo_map(repo_map_path)
    guide_md = tmp_path / "guide.md"
    guide_md.write_text("<!-- src: core/does_not_exist.py -->\nThe `SomeConcept` is prose.\n", encoding="utf-8")
    report_dir = tmp_path / "report"
    report_dir.mkdir()

    result = _run_cli([str(guide_md), str(repo_map_path), "--report", str(report_dir)])

    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    lines = result.stderr.strip().splitlines()
    assert lines[-1].startswith("error:")
    assert result.stderr.index("core/does_not_exist.py") < result.stderr.index(lines[-1])
    assert result.stderr.index("SomeConcept") < result.stderr.index(lines[-1])
