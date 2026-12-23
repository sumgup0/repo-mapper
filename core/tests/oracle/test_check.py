"""Tests for ``check`` -- validating a guide's claims against repo-map.json (Task 33).

This is the oracle's core: given an already-assembled ``repo-map.json``-shaped
dict (as produced by ``repomapper.scan.assemble.build_detail``/``build_map``)
and a guide's raw Markdown text, decide which of the guide's claims
(``extract_claims``, Task 32) are real and which are fabricated.

Three valid-reference sets are reconciled from ``repo_map["detail"]`` (see
``repomapper/oracle/identifiers.py``'s module docstring and the milestone
brief for the full reconciliation rationale):

1. literal file paths (``detail["files"][*]["path"]``)
2. the reconstructed Python dotted-module namespace
   (``build_module_map`` over those same file paths -- NOT anything stored
   in repo-map.json directly)
3. coarse top-level module/directory groupings (``detail["modules"][*]["name"]``)

A reference that resolves against none of the three, but whose path sits
under one of ``detail["ignored_paths"]``'s entries, is downgraded to a soft
flag rather than a hard failure (the scanner deliberately never walked that
path -- it may be real, just out of scope, not necessarily fabricated).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from repomapper.oracle.identifiers import check
from repomapper.scan.assemble import build_detail

_CORE_DIR = Path(__file__).resolve().parents[2]


def _hand_built_repo_map(files=None, modules=None, ignored_paths=None) -> dict:
    """A minimal repo-map.json-shaped dict with only the keys ``check`` reads."""
    return {
        "detail": {
            "files": files if files is not None else [],
            "modules": modules if modules is not None else [],
            "ignored_paths": ignored_paths if ignored_paths is not None else [],
        }
    }


def _run_git(args, cwd):
    import subprocess

    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _mk_real_repo(tmp_path):
    """A tiny real git repo, scanned via the real ``build_detail`` (not a hand-built dict)."""
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "pkg").mkdir()
    (tmp_path / "core" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "core" / "pkg" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "core" / "a.py").write_text("import os\n", encoding="utf-8")
    (tmp_path / "core" / "b.py").write_text("import os\n", encoding="utf-8")

    _run_git(["init", "-q"], tmp_path)
    _run_git(["config", "user.email", "test@example.com"], tmp_path)
    _run_git(["config", "user.name", "Test"], tmp_path)
    _run_git(
        ["add", "core/pkg/__init__.py", "core/pkg/mod.py", "core/a.py", "core/b.py"],
        tmp_path,
    )
    _run_git(["commit", "-q", "-m", "initial"], tmp_path)
    return tmp_path


# --- Real scanner output (not a hand-built dict) ----------------------------


def test_citation_of_real_file_no_hard_failure_real_scanner(tmp_path):
    root = _mk_real_repo(tmp_path)
    detail = build_detail(root, "HEAD")
    repo_map = {"detail": detail}

    md = "<!-- src: core/a.py -->"
    report = check(repo_map, md)

    assert report.hard_failures == []
    assert report.ok is True


def test_citation_of_fabricated_file_hard_failure_real_scanner(tmp_path):
    root = _mk_real_repo(tmp_path)
    detail = build_detail(root, "HEAD")
    repo_map = {"detail": detail}

    md = "<!-- src: core/zzz.py -->"
    report = check(repo_map, md)

    assert report.ok is False
    assert len(report.hard_failures) == 1
    assert "core/zzz.py" in report.hard_failures[0]


def test_mermaid_dotted_symbol_resolves_via_real_module_map(tmp_path):
    root = _mk_real_repo(tmp_path)
    detail = build_detail(root, "HEAD")
    repo_map = {"detail": detail}

    # core/pkg/mod.py's full-path dotted module name is "core.pkg.mod"
    # (build_module_map always derives that key from the ENTIRE relative
    # path). Since the dual-key change, a stripped "importable name" key
    # would ALSO exist when a package dir (__init__.py) marks the import
    # root -- but this fixture ships no __init__.py files, so only the
    # full-path key applies here. Only resolvable via the reconstructed
    # dotted-module map, not a literal files[] path match.
    md = "```mermaid\nflowchart TD\n  A[core/a.py] --> B[core.pkg.mod]\n```\n"
    report = check(repo_map, md)

    assert report.hard_failures == []
    assert report.ok is True


def test_mermaid_fabricated_dotted_symbol_hard_failure_real_scanner(tmp_path):
    root = _mk_real_repo(tmp_path)
    detail = build_detail(root, "HEAD")
    repo_map = {"detail": detail}

    md = "```mermaid\nflowchart TD\n  A[core/a.py] --> B[pkg.nonexistent]\n```\n"
    report = check(repo_map, md)

    assert report.ok is False
    assert any("pkg.nonexistent" in failure for failure in report.hard_failures)


# --- Hand-built dicts: precise scenario coverage ----------------------------


def test_citation_of_listed_file_ok():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}, {"path": "core/b.py", "lang": "python"}]
    )
    md = "<!-- src: core/a.py -->"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True


def test_citation_of_missing_file_hard_failure_names_path():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}, {"path": "core/b.py", "lang": "python"}]
    )
    md = "<!-- src: core/zzz.py -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert len(report.hard_failures) == 1
    assert "core/zzz.py" in report.hard_failures[0]


def test_mermaid_dotted_symbol_resolves_via_build_module_map():
    # build_module_map derives the dotted name from the file's ENTIRE
    # relative path (root-relative), so "pkg.mod" as a dotted symbol
    # corresponds to a file literally at "pkg/mod.py" -- matching the
    # milestone brief's own pkg.mod example exactly.
    repo_map = _hand_built_repo_map(files=[{"path": "pkg/mod.py", "lang": "python"}])
    md = "```mermaid\nflowchart TD\n  A[pkg.mod] --> B[pkg.mod]\n```\n"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True


def test_mermaid_ref_written_as_the_real_importable_name_resolves():
    # A guide about a src-layout repo cites the module name its own code
    # imports ("repomapper.scan.inventory"), not the scan-root-relative
    # "core.repomapper.scan.inventory". build_module_map keys both, so the
    # honest citation is not reported as a fabrication.
    repo_map = _hand_built_repo_map(
        files=[
            {"path": "core/repomapper/__init__.py", "lang": "python"},
            {"path": "core/repomapper/scan/__init__.py", "lang": "python"},
            {"path": "core/repomapper/scan/inventory.py", "lang": "python"},
        ]
    )
    md = "```mermaid\nflowchart TD\n  A[repomapper.scan.inventory] --> B[core.repomapper.scan.inventory]\n```\n"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True


def test_mermaid_ref_stripped_past_the_package_root_still_hard_fails():
    # Only leading segments ABOVE the top-level package are stripped.
    # "scan.inventory" drops the package itself and names nothing importable,
    # so it stays a hard failure -- dual keying widens the accepted set by
    # exactly one real name per file, not by every dotted suffix.
    repo_map = _hand_built_repo_map(
        files=[
            {"path": "core/repomapper/__init__.py", "lang": "python"},
            {"path": "core/repomapper/scan/__init__.py", "lang": "python"},
            {"path": "core/repomapper/scan/inventory.py", "lang": "python"},
        ]
    )
    md = "```mermaid\nflowchart TD\n  A[repomapper] --> B[scan.inventory]\n```\n"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("scan.inventory" in failure for failure in report.hard_failures)


def test_mermaid_dotted_symbol_unresolved_hard_failure():
    repo_map = _hand_built_repo_map(files=[{"path": "pkg/mod.py", "lang": "python"}])
    md = "```mermaid\nflowchart TD\n  A[pkg.mod] --> B[pkg.fabricated]\n```\n"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("pkg.fabricated" in failure for failure in report.hard_failures)


def test_coarse_module_name_ref_resolves():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        modules=[{"name": "core", "files": ["core/a.py"]}],
    )
    md = "```mermaid\nflowchart TD\n  A[core] --> B[core]\n```\n"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True


def test_prose_backtick_not_found_is_soft_flag_not_hard_failure():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "The `NoSuchThing` is prose."
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True
    assert any("NoSuchThing" in flag for flag in report.soft_flags)


def test_citation_under_ignored_path_is_soft_flag_not_hard_failure():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        ignored_paths=["node_modules", "vendor"],
    )
    md = "<!-- src: vendor/some_lib/index.js -->"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True
    assert any("vendor/some_lib/index.js" in flag for flag in report.soft_flags)


def test_citation_under_ignored_path_nested_still_advisory():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        ignored_paths=["node_modules"],
    )
    md = "<!-- src: frontend/node_modules/some_pkg/index.js -->"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert any("frontend/node_modules/some_pkg/index.js" in flag for flag in report.soft_flags)


def test_unresolved_ref_not_matching_ignored_paths_is_still_hard_failure():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        ignored_paths=["node_modules", "vendor"],
    )
    md = "<!-- src: core/does/not/exist.py -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("core/does/not/exist.py" in failure for failure in report.hard_failures)


def test_empty_ignored_paths_unresolved_ref_is_hard_failure():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}], ignored_paths=[])
    md = "<!-- src: totally/made/up.py -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("totally/made/up.py" in failure for failure in report.hard_failures)


def test_ok_true_when_only_soft_flags_present():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "<!-- src: core/a.py --> and `SomeConcept` is prose."
    report = check(repo_map, md)
    assert report.ok is True
    assert report.hard_failures == []
    assert any("SomeConcept" in flag for flag in report.soft_flags)


def test_ok_false_when_any_hard_failure_present_even_with_soft_flags():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "<!-- src: core/a.py, core/missing.py --> and `SomeConcept` is prose."
    report = check(repo_map, md)
    assert report.ok is False
    assert any("core/missing.py" in failure for failure in report.hard_failures)
    assert any("SomeConcept" in flag for flag in report.soft_flags)


def test_no_claims_at_all_is_ok():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "Just a plain guide with no citations, diagrams, or backticks."
    report = check(repo_map, md)
    assert report.ok is True
    assert report.hard_failures == []
    assert report.soft_flags == []


# --- Tool artifacts and sentinels (soft, never hard) ------------------------


def test_external_sentinel_node_is_advisory_not_hard_failure():
    # assemble.py emits to_module: "(external)" in truncated maps, so a
    # diagram drawn from one legitimately carries an "(external)" node. That
    # is the tool's own sentinel, not a claim about a file.
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "```mermaid\nflowchart TD\n  A[core/a.py] --> B[(external)]\n```\n"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True
    assert any("external" in flag for flag in report.soft_flags)


def test_citation_of_the_tools_own_artifact_is_advisory_not_hard_failure():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "<!-- src: repo-map.json -->"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True
    assert any("repo-map.json" in flag for flag in report.soft_flags)


def test_fabricated_python_path_still_hard_fails_alongside_tool_artifacts():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "<!-- src: repo-map.json, core/fabricated.py -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("core/fabricated.py" in failure for failure in report.hard_failures)


# --- Bare single-word mermaid tokens are soft, not hard ---------------------
#
# A bare word inside a mermaid node label is ambiguous between a concept
# label ("Repository") and a module claim -- the same ambiguity that already
# makes prose back-ticks soft-only. Dotted and slashed refs stay hard: those
# are unambiguously structural claims.


def test_bare_word_mermaid_label_unresolved_is_advisory_not_hard_failure():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = '```mermaid\nflowchart TD\n  R["Repository"] --> A[core/a.py]\n```\n'
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.ok is True
    assert any("Repository" in flag for flag in report.soft_flags)


def test_bare_word_mermaid_label_that_resolves_is_not_flagged_at_all():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        modules=[{"name": "core", "files": ["core/a.py"]}],
    )
    md = "```mermaid\nflowchart TD\n  A[core/a.py] --> B[core]\n```\n"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert report.soft_flags == []
    assert report.ok is True


def test_dotted_mermaid_label_unresolved_is_still_a_hard_failure():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "```mermaid\nflowchart TD\n  A[core/a.py] --> B[pkg.fake]\n```\n"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("pkg.fake" in failure for failure in report.hard_failures)


def test_bare_word_citation_is_still_a_hard_failure():
    # Only MERMAID-extracted bare words are ambiguous. A citation is a
    # deliberate, explicit claim regardless of its shape.
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "<!-- src: Repository -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("Repository" in failure for failure in report.hard_failures)


# --- Advisory message brevity -----------------------------------------------


def test_ignored_path_advisory_names_only_the_matched_segment():
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        ignored_paths=["node_modules", "vendor", "dist", "build", ".venv"],
    )
    md = "<!-- src: frontend/node_modules/some_pkg/index.js -->"
    report = check(repo_map, md)
    assert report.hard_failures == []
    assert len(report.soft_flags) == 1
    flag = report.soft_flags[0]
    assert "node_modules" in flag
    # The whole ignored list used to be inlined into every flag.
    for unmatched in ("vendor", "dist", "build", ".venv"):
        assert unmatched not in flag


def test_non_list_ignored_paths_is_treated_as_empty_not_a_character_set():
    # A repo-map whose ignored_paths is a bare string would otherwise be
    # frozenset()-ed into a set of CHARACTERS, silently downgrading hard
    # failures whose directory segments happen to be single characters.
    # validate() is the real gate; this guards direct-API callers.
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "lang": "python"}],
        ignored_paths="node_modules",
    )
    md = "<!-- src: n/o/fabricated.py -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert any("n/o/fabricated.py" in failure for failure in report.hard_failures)


def test_multiple_hard_failures_all_reported():
    repo_map = _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}])
    md = "<!-- src: core/missing1.py, core/missing2.py -->"
    report = check(repo_map, md)
    assert report.ok is False
    assert len(report.hard_failures) == 2
    joined = " ".join(report.hard_failures)
    assert "core/missing1.py" in joined
    assert "core/missing2.py" in joined


def test_fabricated_sequence_participant_is_a_hard_failure():
    # Trial finding T21 (2026-12-18): this passed with ok=True before
    # participants were extracted.
    repo_map = _hand_built_repo_map(files=[{"path": "pkg/real.py"}], modules=[{"name": "pkg"}])
    md = (
        "```mermaid\nsequenceDiagram\n"
        "  participant R as pkg/real.py\n  participant G as pkg/ghost.py\n  R->>G: call\n```\n"
    )
    report = check(repo_map, md)
    assert not report.ok
    assert any("'pkg/ghost.py'" in failure for failure in report.hard_failures)
    assert not any("'pkg/real.py'" in failure for failure in report.hard_failures)


# --- TypeScript-era noise in the soft channel (trial findings T11/T25) ------
#
# A trial guide for a TypeScript monorepo drew 863 advisories (2026-12-18).
# About a quarter named things the map already records: directories, declared
# dependencies, npm scripts, env keys, file basenames and Node built-ins.


def _rich_map(**detail):
    base = {
        "files": [{"path": "packages/db/src/app.ts"}, {"path": "apps/web/page.tsx"}],
        "modules": [{"name": "packages", "file_count": 1}, {"name": "apps", "file_count": 1}],
        "ignored_paths": [],
        "manifests": [
            {
                "path": "packages/db/package.json",
                "ecosystem": "npm",
                "declared_dependencies": ["zod", "@acme/core"],
                "scripts": {"typecheck": "tsc --noEmit", "db:migrate": "x"},
            }
        ],
        "config_files": [{"path": ".env.example", "kind": "env", "keys": ["IB_PORT"]}],
        "packages": [{"path": "crates/app/Cargo.toml", "name": "app_core", "ecosystem": "cargo", "depends_on": []}],
    }
    base.update(detail)
    return {"detail": base}


def _prose_flags(md, **detail):
    return check(_rich_map(**detail), md).soft_flags


@pytest.mark.parametrize(
    "token",
    [
        "packages/db",
        "packages/db/",
        "packages/db/src",
        "zod",
        "@acme/core",
        "typecheck",
        "db:migrate",
        "IB_PORT",
        "app.ts",
        "page.tsx",
        "node:crypto",
        "fs",
        "fs/promises",
        "app_core",
    ],
)
def test_prose_token_the_map_records_is_not_flagged(token):
    assert _prose_flags(f"See `{token}` here.") == []


@pytest.mark.parametrize("token", ["packages/d", "packages/ghost", "ghost.ts", "left-pad", "build", "NOPE_KEY", "pkg"])
def test_prose_token_the_map_does_not_record_is_still_flagged(token):
    assert len(_prose_flags(f"See `{token}` here.")) == 1


def test_collapsed_manifests_resolve_no_dependency_names():
    collapsed = [{"path": "packages/db/package.json", "ecosystem": "npm"}]
    assert len(_prose_flags("See `zod`.", manifests=collapsed)) == 1


def test_malformed_optional_sections_are_ignored_not_fatal():
    flags = _prose_flags("See `zod` and `IB_PORT`.", manifests="x", config_files=[None, {"keys": 3}], packages=None)
    assert len(flags) == 2


def test_diagram_node_naming_a_real_directory_passes_the_hard_gate():
    report = check(_rich_map(), "```mermaid\nflowchart TD\n  A[packages/db] --> B[apps/web]\n```\n")
    assert report.ok
    assert report.soft_flags == []


def test_diagram_node_naming_a_missing_directory_still_fails():
    report = check(_rich_map(), "```mermaid\nflowchart TD\n  A[packages/ghost]\n```\n")
    assert not report.ok


def test_citing_a_directory_still_fails_the_hard_gate():
    """A citation is evidence for a claim, so it must name a file or module."""
    report = check(_rich_map(), "<!-- src: packages/db -->\n```mermaid\nflowchart TD\n  A[packages/db]\n```\n")
    assert not report.ok
    assert any("'packages/db'" in failure for failure in report.hard_failures)


def test_dependency_name_never_satisfies_the_hard_gate():
    report = check(_rich_map(), "```mermaid\nflowchart TD\n  A[@acme/core] --> B[packages/db]\n```\n")
    assert not report.ok
    assert any("'@acme/core'" in failure for failure in report.hard_failures)


# --- Exported TypeScript names (schema 1.3) ----------------------------------------
#
# detail.exports lists the names the scanned TypeScript files export. They quiet
# the prose channel only: a symbol is not a file, so it never satisfies a
# citation or a diagram node.


def _exports_map(**detail):
    return _rich_map(exports=["GenericParser", "handleAlert"], **detail)


@pytest.mark.parametrize("token", ["GenericParser", "handleAlert"])
def test_prose_token_naming_an_exported_name_is_not_flagged(token):
    assert check(_exports_map(), f"See `{token}` here.").soft_flags == []


@pytest.mark.parametrize("token", ["GenericParse", "genericparser", "GenericParser.canParse", "Ghost"])
def test_prose_token_that_is_not_an_exported_name_is_still_flagged(token):
    assert len(check(_exports_map(), f"See `{token}` here.").soft_flags) == 1


def test_citing_an_exported_name_still_fails_the_hard_gate():
    report = check(_exports_map(), "<!-- src: GenericParser -->\n")
    assert not report.ok
    assert any("'GenericParser'" in failure for failure in report.hard_failures)


def test_dotted_diagram_node_naming_an_exported_name_still_fails():
    report = check(_exports_map(), "```mermaid\nflowchart TD\n  A[parsers.GenericParser]\n```\n")
    assert not report.ok


def test_bare_diagram_label_naming_an_exported_name_still_draws_its_advisory():
    report = check(_exports_map(), "```mermaid\nflowchart TD\n  A[GenericParser]\n```\n")
    assert report.ok
    assert len(report.soft_flags) == 1
    assert "diagram label 'GenericParser'" in report.soft_flags[0]


def test_map_without_exports_resolves_no_symbols():
    assert len(check(_rich_map(), "See `GenericParser`.").soft_flags) == 1


def test_malformed_exports_are_ignored_not_fatal():
    assert len(check(_rich_map(exports="GenericParser"), "See `GenericParser`.").soft_flags) == 1


# --- scan: citations name a field of the map ---------------------------------------
#
# A number the scanner produced has no source file that shows it (trial finding
# T7, 2026-12-17). ``<!-- scan: detail.files -->`` cites the map instead, and
# like every citation it must resolve.


def _map_with_fields() -> dict:
    repo_map = _hand_built_repo_map(
        files=[{"path": "core/a.py", "loc": 3}, {"path": "core/b.py"}],
        modules=[{"name": "core", "file_count": 2}],
    )
    repo_map["truncation_applied"] = False
    repo_map["summary"] = {"stub_count": 0, "edge_counts": {"unresolved": 1}}
    repo_map["detail"]["stubs"] = []
    return repo_map


@pytest.mark.parametrize(
    "field",
    [
        "detail.files",
        "summary.stub_count",
        "summary.edge_counts.unresolved",
        "truncation_applied",
        "detail.stubs",
        "detail.stubs[]",
        "detail.files[]",
        "detail.files[].path",
        "detail.files[].loc",
    ],
)
def test_scan_citation_of_a_map_field_passes(field):
    """A field that is empty, zero or false is still there; ``loc`` is in one record only."""
    report = check(_map_with_fields(), f"The scan lists 2 files.\n<!-- scan: {field} -->\n")
    assert (report.hard_failures, report.soft_flags, report.ok) == ([], [], True)


@pytest.mark.parametrize(
    "field",
    [
        "detail.nonsense",
        "files",
        "detail.files.path",
        "detail.files[].size_bytes",
        "detail.stubs[].line",
        "summary[]",
        "summary.stub_count.total",
        "detail.",
        "detail.files[0].path",
        "core/a.py",
        "core",
        "repo-map.json",
        "412 files",
    ],
)
def test_scan_citation_that_is_not_a_map_field_is_a_hard_failure(field):
    """No carve-out applies: not for a real file, a module name or a tool artifact."""
    report = check(_map_with_fields(), f"<!-- scan: {field} -->\n")
    assert report.ok is False
    assert report.hard_failures == [f"unknown map field: '{field}' is not in repo-map.json."]


def test_every_entry_of_a_scan_citation_is_checked_once():
    md = "<!-- scan: detail.files, detail.nope,\n  detail.gone -->\n<!-- SCAN: detail.nope -->\n"
    assert check(_map_with_fields(), md).hard_failures == [
        "unknown map field: 'detail.gone' is not in repo-map.json.",
        "unknown map field: 'detail.nope' is not in repo-map.json.",
    ]


def test_a_map_field_in_a_src_citation_is_still_a_hard_failure():
    report = check(_map_with_fields(), "<!-- src: detail.files -->\n")
    assert report.ok is False


def test_scan_citation_shown_as_an_example_is_not_checked():
    md = "Write `<!-- scan: detail.nope -->`.\n\n```markdown\n<!-- scan: detail.nope -->\n```\n"
    assert check(_map_with_fields(), md).hard_failures == []


# --- Audit fixes: false passes and a false failure in the diagram channel ------


def _one_file_map() -> dict:
    return _hand_built_repo_map(files=[{"path": "core/a.py", "lang": "python"}], modules=[{"name": "core"}])


def test_citation_after_a_stray_triple_backtick_is_checked_and_fails():
    md = "Diagrams go in a ```mermaid fence.\n\n<!-- src: core/fabricated.py -->\n\nSee `core/a.py` for more.\n"
    report = check(_one_file_map(), md)
    assert report.ok is False
    assert any("'core/fabricated.py'" in failure for failure in report.hard_failures)


def test_unlabelled_flowchart_node_naming_a_missing_file_is_a_hard_failure():
    report = check(_one_file_map(), "```mermaid\nflowchart LR\n  core/fake.py --> core/a.py\n```\n")
    assert report.ok is False
    assert [failure for failure in report.hard_failures if "'core/fake.py'" in failure]
    assert not any("'core/a.py'" in failure for failure in report.hard_failures)


def test_unlabelled_flowchart_node_naming_a_real_file_passes():
    report = check(_one_file_map(), "```mermaid\nflowchart LR\n  core/a.py --> B\n```\n")
    assert (report.hard_failures, report.soft_flags, report.ok) == ([], [], True)


def test_line_break_tag_in_a_concept_label_draws_no_failure_and_no_advisory():
    report = check(_one_file_map(), '```mermaid\nflowchart TD\n  A["Deterministic scanner<br/>walks the tree"]\n```\n')
    assert (report.hard_failures, report.soft_flags, report.ok) == ([], [], True)


def test_unresolved_slashed_concept_label_is_still_a_hard_failure():
    """Diagram cookbook, label discipline: an unresolved slashed label breaks the build."""
    report = check(_one_file_map(), '```mermaid\nflowchart TD\n  A["CI/CD"]\n```\n')
    assert report.ok is False
    assert any("'CI/CD'" in failure for failure in report.hard_failures)


# --- Guide text shown in a message is escaped (audit, 2026-12-22) -------------------
#
# check_identifiers.py prints these messages to a terminal, so an escape
# sequence or line break written into a citation must not reach it raw: it could
# erase the checker's own lines or forge new ones.


def _assert_shown_escaped(message: str) -> None:
    assert "\\x1b" in message
    assert "\x1b" not in message
    assert "\n" not in message


def test_control_characters_in_a_cited_path_are_escaped_in_the_hard_failure():
    report = check(_hand_built_repo_map(), "<!-- src: core/x\x1b[2K\nfake.py -->\n")
    assert len(report.hard_failures) == 1
    _assert_shown_escaped(report.hard_failures[0])
    assert "'core/x\\x1b[2K\\nfake.py'" in report.hard_failures[0]


def test_control_characters_in_a_prose_token_are_escaped_in_the_advisory():
    report = check(_hand_built_repo_map(), "The `bad\x1b[2K\ntoken` is prose.\n")
    assert len(report.soft_flags) == 1
    _assert_shown_escaped(report.soft_flags[0])


def test_control_characters_in_an_unknown_scan_field_are_escaped_in_the_hard_failure():
    report = check(_hand_built_repo_map(), "<!-- scan: detail.\x1b[2K\nnope -->\n")
    assert len(report.hard_failures) == 1
    _assert_shown_escaped(report.hard_failures[0])


def test_ordinary_and_non_ascii_references_are_shown_exactly_as_written():
    report = check(_hand_built_repo_map(), "<!-- src: core/zzz.py, caf\u00e9.py -->\n")
    assert report.hard_failures == [
        "unresolved reference: 'caf\u00e9.py' does not match any scanned file, "
        "module, or import-graph symbol -- likely fabricated.",
        "unresolved reference: 'core/zzz.py' does not match any scanned file, "
        "module, or import-graph symbol -- likely fabricated.",
    ]
