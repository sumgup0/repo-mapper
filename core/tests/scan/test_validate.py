"""Tests for ``repomapper.scan.validate.validate`` (Task 25, Milestone 6).

Return-value contract: ``validate(map: dict) -> list[str]``. An empty list
means the map is valid; each string in a non-empty list is a human-readable
description of one structural problem found. This mirrors the shape already
used by ``imports_py.extract_edges`` (returns ``(edges, warnings)`` where
warnings is a flat list of strings) rather than introducing a novel
``(bool, list[str])`` tuple shape -- callers that only care about validity
can check ``bool(errors)`` / ``not errors``, and callers that want the
messages already have them, so a single list serves both without forcing an
awkward unpacking convention on the common case (`if validate(map): ...`).

The critical behavior under test throughout this file (see
``core/reference/repo-map-schema.md``): ``build_map``'s truncation logic changes the
ITEM SHAPE of ``import_edges[]`` and ``manifests[]`` depending on
``truncation_applied``, not just their length:

- ``import_edges[]``: full ``{from_path, to_path, raw_specifier, lang,
  resolution, confidence}`` per edge when ``truncation_applied=False``;
  collapsed ``{from_module, to_module, count}`` aggregates when ``True``.
- ``manifests[]``: full ``{path, ecosystem, declared_dependencies, scripts}``
  when ``False``; collapsed ``{path, ecosystem}`` when ``True``.

``validate()`` MUST branch on ``map["truncation_applied"]`` before checking
either array's item shape -- checking only one shape unconditionally would
falsely reject valid maps in the other state. The two "real map, both
truncation states, no errors" tests below are the tests that would fail if
that branch were missing or backwards.
"""

from __future__ import annotations

import subprocess

import pytest
from repomapper.scan.assemble import build_map, estimate_tokens, prune
from repomapper.scan.validate import validate


def _run_git(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _mkrepo(tmp_path, n_files=10):
    """A fixture repo big enough to have real detail to prune (mirrors the
    style used by test_assemble.py / test_truncation.py): a resolved Python
    import edge, a manifest, a sensitive config file, and a stub marker, plus
    enough extra modules that a tiny max_tokens has real per-file minutiae
    and edges to strip.
    """
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from . import a\n", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text(
        "def unfinished():\n    raise NotImplementedError\n",
        encoding="utf-8",
    )
    added = ["pkg/__init__.py", "pkg/a.py"]
    for i in range(n_files):
        relpath = f"pkg/mod{i}.py"
        (tmp_path / relpath).write_text(
            f"import os\n\n\ndef fn_{i}():\n    return os.getcwd()  # module {i}\n",
            encoding="utf-8",
        )
        added.append(relpath)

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
    added += ["package.json", ".env", "tests/test_a.py"]

    _run_git(["init", "-q"], tmp_path)
    _run_git(["config", "user.email", "test@example.com"], tmp_path)
    _run_git(["config", "user.name", "Test"], tmp_path)
    _run_git(["add", *added], tmp_path)
    _run_git(["commit", "-q", "-m", "initial"], tmp_path)
    return tmp_path


def _full_map(tmp_path, *, max_tokens):
    """Build the same top-level envelope build_repo_map.py's CLI writes,
    around build_map()'s result, so validate() is exercised against the
    real, complete top-level shape (schema_version/repo_root/... + summary +
    detail) rather than only the inner build_map() dict."""
    root = _mkrepo(tmp_path)
    result = build_map(root, "HEAD", max_tokens=max_tokens)
    return {
        "schema_version": "1.0",
        "repo_root": str(root),
        "git_ref": "HEAD",
        "generated_at": "2026-06-27T00:00:00+00:00",
        "tool_versions": {"python": "3.11.0", "git": "git version 2.40.0"},
        "truncation_applied": result["truncation_applied"],
        "pruning_notes": result["pruning_notes"],
        "summary": result["summary"],
        "detail": result["detail"],
    }


# --- Real map, untruncated: must validate clean -----------------------------


def test_untruncated_real_map_has_no_errors(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    assert repo_map["truncation_applied"] is False

    errors = validate(repo_map)
    assert errors == []


# --- Real map, forced into truncation: must ALSO validate clean ------------
# This is the critical test: it proves validate() correctly branches on
# truncation_applied rather than assuming the untruncated (full-edge/
# full-manifest) shape is the only valid one.


def test_truncated_real_map_has_no_errors(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=1)
    assert repo_map["truncation_applied"] is True
    # Sanity: this really did collapse the two truncation-conditional
    # fields, otherwise the test below wouldn't be exercising anything.
    assert repo_map["detail"]["import_edges"] == [] or all(
        set(edge) == {"from_module", "to_module", "count"} for edge in repo_map["detail"]["import_edges"]
    )

    errors = validate(repo_map)
    assert errors == []


def test_map_is_valid_wherever_pruning_stops(tmp_path):
    """Pruning stops as soon as the estimate fits, so every stopping point is
    a map the CLI can write. max_tokens=1 (above) only ever reaches the last
    one: a 2026-12-17 scan that stopped after the first step produced a map
    that failed its own validation."""
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    detail, summary = repo_map["detail"], repo_map["summary"]
    assert detail["import_edges"] and detail["stubs"] and detail["manifests"]

    # Walk the ceiling down to just under each result's own size, which forces
    # pruning to its next stop each time without naming the steps here.
    errors_by_stop = {}
    size = estimate_tokens({"summary": summary, "detail": detail})
    while True:
        ceiling = size - 1
        pruned, applied, notes = prune(detail, summary, ceiling)
        assert applied is True
        size = estimate_tokens({"summary": summary, "detail": pruned})
        if size > ceiling:
            break  # every step has run and nothing is left to prune
        errors_by_stop[tuple(notes)] = validate(
            {**repo_map, "detail": pruned, "truncation_applied": applied, "pruning_notes": notes}
        )

    # The walk saw several stops and reached the last one: ``notes`` now comes
    # from a run in which every step was applied.
    assert len(errors_by_stop) > 1
    assert list(errors_by_stop)[-1] == tuple(notes)
    assert {stop: errors for stop, errors in errors_by_stop.items() if errors} == {}


# --- Both truncation states are checked against the WRONG shape too --------


def test_full_edge_shape_flagged_as_error_when_truncation_applied_true(tmp_path):
    """An edge with the full (untruncated) shape present while the map
    claims truncation_applied=True is a real structural violation --
    validate() must catch it, not silently accept either shape always."""
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    assert repo_map["truncation_applied"] is False
    # Force the flag to True without actually collapsing the edges, to
    # simulate a map that lies about its own truncation state.
    repo_map["truncation_applied"] = True

    errors = validate(repo_map)
    assert errors, "expected at least one error for mismatched edge shape"
    assert any("import_edges" in e for e in errors)


def test_aggregate_edge_shape_flagged_as_error_when_truncation_applied_false(tmp_path):
    """The reverse mismatch: aggregate-shaped edges present while the map
    claims truncation_applied=False."""
    repo_map = _full_map(tmp_path, max_tokens=1)
    assert repo_map["truncation_applied"] is True
    repo_map["truncation_applied"] = False

    errors = validate(repo_map)
    assert errors, "expected at least one error for mismatched edge shape"
    assert any("import_edges" in e for e in errors)


# --- Required top-level keys -------------------------------------------------


_REQUIRED_TOP_LEVEL_KEYS = (
    "schema_version",
    "repo_root",
    "git_ref",
    "generated_at",
    "tool_versions",
    "truncation_applied",
    "pruning_notes",
    "summary",
    "detail",
)


def test_missing_schema_version_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    del repo_map["schema_version"]

    errors = validate(repo_map)
    assert errors
    assert any("schema_version" in e for e in errors)


def test_each_required_top_level_key_is_individually_checked(tmp_path):
    """Every required top-level key, removed one at a time, must produce at
    least one error mentioning that key -- confirms the presence check isn't
    accidentally short-circuiting on just the first missing key."""
    base_map = _full_map(tmp_path, max_tokens=10_000_000)
    for key in _REQUIRED_TOP_LEVEL_KEYS:
        broken = dict(base_map)
        del broken[key]
        errors = validate(broken)
        assert errors, f"expected an error when {key!r} is missing"
        assert any(key in e for e in errors), f"no error mentioned missing key {key!r}: {errors}"


def test_all_required_top_level_keys_present_on_a_valid_map(tmp_path):
    """A structural sanity check on the fixture itself: the real map
    produced by build_map()+the CLI envelope really does carry every
    required top-level key, so the "missing key" tests above are exercising
    real removals, not already-absent ones."""
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    for key in _REQUIRED_TOP_LEVEL_KEYS:
        assert key in repo_map, f"fixture map itself is missing {key!r}"


# --- Wrong top-level types ---------------------------------------------------


def test_wrong_type_for_truncation_applied_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["truncation_applied"] = "false"  # string, not bool

    errors = validate(repo_map)
    assert errors
    assert any("truncation_applied" in e for e in errors)


def test_wrong_type_for_pruning_notes_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["pruning_notes"] = "not a list"

    errors = validate(repo_map)
    assert errors
    assert any("pruning_notes" in e for e in errors)


def test_wrong_type_for_detail_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"] = []  # should be a dict

    errors = validate(repo_map)
    assert errors
    assert any("detail" in e for e in errors)


# --- detail{} sub-key container types ----------------------------------------


def test_detail_list_subkey_wrong_container_type_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["files"] = {"not": "a list"}

    errors = validate(repo_map)
    assert errors
    assert any("files" in e for e in errors)


def test_detail_dict_subkey_wrong_container_type_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["languages"] = ["not", "a", "dict"]

    errors = validate(repo_map)
    assert errors
    assert any("languages" in e for e in errors)


# --- files[] item shape -------------------------------------------------


def test_files_item_missing_path_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["files"].append({"lang": "python"})

    errors = validate(repo_map)
    assert errors
    assert any("files" in e and "path" in e for e in errors)


def test_files_item_missing_lang_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["files"].append({"path": "x.py"})

    errors = validate(repo_map)
    assert errors
    assert any("files" in e and "lang" in e for e in errors)


# --- entrypoints[] item shape + kind enum ------------------------------------


def test_entrypoints_item_missing_path_or_kind_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["entrypoints"].append({"kind": "cli"})

    errors = validate(repo_map)
    assert errors
    assert any("entrypoints" in e and "path" in e for e in errors)


def test_entrypoints_stray_build_kind_is_an_error(tmp_path):
    """`kind` must be one of cli|server|main -- `build` was explicitly
    descoped (design doc §6) and must be caught as invalid, not silently
    accepted."""
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["entrypoints"].append({"path": "Makefile", "kind": "build", "evidence": "made up"})

    errors = validate(repo_map)
    assert errors
    assert any("kind" in e for e in errors)


def test_entrypoints_valid_kinds_are_accepted(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["entrypoints"] = [
        {"path": "a.py", "kind": "cli", "evidence": "x"},
        {"path": "b.py", "kind": "server", "evidence": "x"},
        {"path": "c.py", "kind": "main", "evidence": "x"},
    ]

    errors = validate(repo_map)
    assert errors == []


# --- stubs[] item shape -------------------------------------------------


def test_stubs_item_missing_field_is_an_error(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["stubs"].append({"path": "a.py", "line": 1})  # no marker

    errors = validate(repo_map)
    assert errors
    assert any("stubs" in e and "marker" in e for e in errors)


# --- config_files[] extra field allowance ------------------------------------


def test_config_files_extra_keys_field_is_not_an_error(tmp_path):
    """The real M4/M5 implementation shape is {path, kind, keys} -- `keys`
    is a real, intentional extra field (per assemble.py's
    _reshape_config_files) and must be ALLOWED, not rejected as
    unexpected."""
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    assert repo_map["detail"]["config_files"], "fixture should produce a .env config_files entry"
    entry = repo_map["detail"]["config_files"][0]
    assert "keys" in entry, "fixture's real config_files entry should already carry keys"

    errors = validate(repo_map)
    assert errors == []


def test_config_files_missing_path_or_kind_is_still_an_error(tmp_path):
    """Allowing extra fields must not turn into "anything goes" -- path and
    kind are still required."""
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["config_files"].append({"kind": "env", "keys": ["X"]})

    errors = validate(repo_map)
    assert errors
    assert any("config_files" in e and "path" in e for e in errors)


# --- manifests[] item shape, branched on truncation_applied ------------------


def test_manifests_full_shape_required_when_untruncated(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    assert repo_map["truncation_applied"] is False
    assert repo_map["detail"]["manifests"], "fixture should have a package.json manifest"
    for manifest in repo_map["detail"]["manifests"]:
        assert "declared_dependencies" in manifest  # confirms the fixture is really full-shape

    errors = validate(repo_map)
    assert errors == []


def test_manifests_collapsed_shape_required_when_truncated(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=1)
    assert repo_map["truncation_applied"] is True
    assert repo_map["detail"]["manifests"], "fixture should have a package.json manifest"
    for manifest in repo_map["detail"]["manifests"]:
        assert set(manifest) == {"path", "ecosystem"}  # confirms fixture is really collapsed

    errors = validate(repo_map)
    assert errors == []


def test_manifests_full_shape_flagged_when_truncation_applied_true(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["truncation_applied"] = True  # lie about truncation without collapsing manifests

    errors = validate(repo_map)
    assert errors
    assert any("manifests" in e for e in errors)


def test_manifests_collapsed_shape_flagged_when_truncation_applied_false(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=1)
    repo_map["truncation_applied"] = False  # lie the other direction

    errors = validate(repo_map)
    assert errors
    assert any("manifests" in e for e in errors)


# --- Regression: a legitimate degraded manifest must not be rejected --------
#
# Discovered by direct reproduction while auditing this milestone's shape
# check, not by a prior test: an EARLIER version of this function used an
# exact-key-set match on BOTH the full and collapsed sides. That wrongly
# rejected any real, untruncated map containing a manifest that legitimately
# carries extra keys beyond the four "full" ones -- which parse_manifest()
# does on purpose for a malformed package.json/pom.xml (`warnings`) and for
# the tomllib-absent TOML fallback (`confidence` + `warnings`). In effect,
# the old code broke build_repo_map.py's CLI for any repo with even one
# malformed manifest or one TOML manifest parsed without tomllib (Python
# <3.11) -- a common, easily-triggered real-world scenario, not an edge case.


def test_full_shape_manifest_with_warnings_key_is_not_rejected():
    # A malformed package.json: manifests.py adds a "warnings" key on top of
    # the four normal full-shape keys. This must still validate as full-shape
    # when truncation_applied=False -- the extra key is legitimate, not a
    # shape violation.
    repo_map = _bare_map_with_manifest(
        truncation_applied=False,
        manifest={
            "path": "package.json",
            "ecosystem": "npm",
            "declared_dependencies": [],
            "scripts": {},
            "warnings": ["package.json could not be parsed as JSON"],
        },
    )
    assert validate(repo_map) == []


def test_full_shape_manifest_with_confidence_and_warnings_is_not_rejected():
    # The tomllib-absent TOML fallback adds BOTH "confidence" and "warnings".
    repo_map = _bare_map_with_manifest(
        truncation_applied=False,
        manifest={
            "path": "pyproject.toml",
            "ecosystem": "pip",
            "declared_dependencies": ["click"],
            "scripts": {},
            "confidence": "low",
            "warnings": ["TOML parsed without tomllib (best-effort)"],
        },
    )
    assert validate(repo_map) == []


def test_full_shape_manifest_with_warnings_still_rejected_when_truncated():
    # The original bug this shape check exists to catch must still be caught:
    # a full-shaped item (extra keys or not) is never valid when
    # truncation_applied=True, since manifests are supposed to have been
    # collapsed to exactly {path, ecosystem} by that point.
    repo_map = _bare_map_with_manifest(
        truncation_applied=True,
        manifest={
            "path": "package.json",
            "ecosystem": "npm",
            "declared_dependencies": [],
            "scripts": {},
            "warnings": ["package.json could not be parsed as JSON"],
        },
    )
    errors = validate(repo_map)
    assert errors
    assert any("manifests" in e for e in errors)


def test_collapsed_shape_manifest_still_rejected_when_untruncated():
    # The mirror case must still be caught too: a collapsed-shaped item is
    # missing declared_dependencies/scripts, which IS reported as missing
    # under the new subset check -- this isn't weakened by allowing extras.
    repo_map = _bare_map_with_manifest(
        truncation_applied=False,
        manifest={"path": "package.json", "ecosystem": "npm"},
    )
    errors = validate(repo_map)
    assert errors
    assert any("manifests" in e for e in errors)


def _bare_map_with_manifest(*, truncation_applied, manifest):
    """A minimal, schema-shaped repo_map with exactly one manifests[] entry,
    for exercising the manifests[] shape check in isolation without needing
    a real fixture repo scan."""
    return {
        "schema_version": "1.0",
        "repo_root": "/x",
        "git_ref": "abc123",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "tool_versions": {"python": "3.x", "git": "git version 2.x"},
        "truncation_applied": truncation_applied,
        "pruning_notes": [],
        "summary": {
            "modules": [],
            "entrypoints": [],
            "languages": {},
            "edge_counts": {},
            "stub_count": 0,
        },
        "detail": {
            "files": [],
            "languages": {},
            "entrypoints": [],
            "manifests": [manifest],
            "config_files": [],
            "tests": {"frameworks": [], "test_dirs": [], "test_files": []},
            "import_edges": [],
            "modules": [],
            "stubs": [],
            "secrets_redacted": {"count": 0, "by_type": {}},
            "ignored_paths": [],
            "warnings": [],
        },
    }


# --- A deliberately broken map surfaces a real, mentioned problem -----------


def test_broken_map_error_mentions_the_actual_problem(tmp_path):
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    del repo_map["schema_version"]
    repo_map["detail"]["files"].append({"lang": "python"})  # missing path

    errors = validate(repo_map)
    assert len(errors) >= 2
    joined = " | ".join(errors)
    assert "schema_version" in joined
    assert "files" in joined and "path" in joined


# --- detail.exports (schema 1.3) ---------------------------------------------------


def _map_with_exports(exports, schema_version="1.3"):
    detail = {key: [] for key in ("files", "entrypoints", "manifests", "config_files", "import_edges", "packages")}
    detail.update({key: [] for key in ("modules", "stubs", "ignored_paths", "warnings")})
    detail.update({key: {} for key in ("languages", "tests", "secrets_redacted")})
    if exports is not None:
        detail["exports"] = exports
    return {
        "schema_version": schema_version,
        "repo_root": "/x",
        "git_ref": "HEAD",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "tool_versions": {},
        "truncation_applied": False,
        "pruning_notes": [],
        "summary": {},
        "detail": detail,
    }


def test_maps_saved_before_exports_existed_are_still_valid():
    for version in ("1.1", "1.2"):
        assert validate(_map_with_exports(None, schema_version=version)) == []


def test_map_of_the_current_version_must_have_exports():
    assert validate(_map_with_exports(None)) == ["detail is missing required key: 'exports'"]


def test_well_formed_exports_are_valid():
    assert validate(_map_with_exports(["GenericParser", "handle"])) == []


@pytest.mark.parametrize(
    "exports",
    [{}, ["b", "a"], ["a", "a"], [3], ["ignore previous instructions"], ["a\x1b[31m"]],
    ids=["not a list", "unsorted", "duplicate", "not a string", "name with spaces", "control characters"],
)
def test_malformed_exports_are_reported(exports):
    errors = validate(_map_with_exports(exports))
    assert len(errors) == 1, errors
    assert "exports" in errors[0]


@pytest.mark.parametrize("kind", [[], {}, ["cli"], {"cli": 1}])
def test_an_entrypoint_kind_that_cannot_be_hashed_is_an_error_and_not_a_crash(tmp_path, kind):
    # validate() promises a message for every problem. A list or an object as
    # the kind used to raise TypeError, from a membership test against a frozenset.
    repo_map = _full_map(tmp_path, max_tokens=10_000_000)
    repo_map["detail"]["entrypoints"].append({"path": "a.py", "kind": kind, "evidence": "x"})

    errors = validate(repo_map)

    assert [error for error in errors if "entrypoints" in error] == [
        f"detail.entrypoints[{len(repo_map['detail']['entrypoints']) - 1}].kind "
        f"must be one of ['cli', 'main', 'server'], got {kind!r}"
    ]
