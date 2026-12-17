"""``detail.packages[]``: the declared dependency graph between Cargo packages.

Every manifest here is synthetic. An edge is only ever drawn from parsed
manifest evidence: a ``path`` dependency that leads to a scanned package with
the expected name.
"""

from __future__ import annotations

import pytest
from repomapper.scan import toml_manifests
from repomapper.scan.assemble import build_detail, prune, summarize
from repomapper.scan.validate import validate

requires_tomllib = pytest.mark.skipif(
    toml_manifests.tomllib is None,
    reason="the Cargo package graph requires stdlib tomllib (3.11+)",
)

_UNRESOLVED = "{}: a Cargo path dependency does not lead to a scanned package of that name; no edge recorded"
_NO_WORKSPACE = "{}: inherits Cargo dependencies that its workspace manifest does not settle; edges may be missing"
_NO_PARSER = "Cargo package graph not extracted: reading Cargo.toml requires Python 3.11+"


def _detail(tmp_path, manifests):
    """Write ``{directory: Cargo.toml text}`` and scan it."""
    for directory, text in manifests.items():
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
        (tmp_path / directory / "Cargo.toml").write_text(text, encoding="utf-8")
    return build_detail(tmp_path, "HEAD", plain_dir=True)


def _package(name, rest=""):
    return f'[package]\nname = "{name}"\nedition = "2021"\n{rest}'


def _edges(detail):
    """{package name: {dependency name: kind}}, resolved through the paths."""
    names = {package["path"]: package["name"] for package in detail["packages"]}
    return {
        package["name"]: {names[dep["path"]]: dep["kind"] for dep in package["depends_on"]}
        for package in detail["packages"]
    }


@requires_tomllib
def test_path_dependency_becomes_an_edge_between_manifests(tmp_path):
    detail = _detail(
        tmp_path,
        {
            "app": _package("app", '[dependencies]\ncore = { path = "../core" }\nserde = "1"\n'),
            "core": _package("core"),
        },
    )
    assert detail["packages"] == [
        {
            "path": "app/Cargo.toml",
            "name": "app",
            "ecosystem": "cargo",
            "depends_on": [{"path": "core/Cargo.toml", "kind": "normal"}],
        },
        {"path": "core/Cargo.toml", "name": "core", "ecosystem": "cargo", "depends_on": []},
    ]


@requires_tomllib
def test_workspace_inherited_paths_resolve_from_the_workspace_root(tmp_path):
    detail = _detail(
        tmp_path,
        {
            ".": '[workspace]\nmembers = ["crates/*"]\n[workspace.dependencies]\n'
            'core = { path = "crates/core" }\nserde = "1"\n',
            "crates/app": _package("app", "[dependencies]\ncore.workspace = true\nserde = { workspace = true }\n"),
            "crates/core": _package("core"),
        },
    )
    assert _edges(detail) == {"app": {"core": "normal"}, "core": {}}
    assert not any("Cargo" in warning for warning in detail["warnings"])


@requires_tomllib
def test_renamed_dependency_is_matched_by_its_real_package_name(tmp_path):
    detail = _detail(
        tmp_path,
        {
            ".": '[workspace]\nmembers = ["*"]\n[workspace.dependencies]\n'
            'two = { path = "two", package = "acme-two" }\n',
            "app": _package(
                "app",
                '[dependencies]\none = { path = "../one", package = "acme-one" }\ntwo.workspace = true\n',
            ),
            "one": _package("acme-one"),
            "two": _package("acme-two"),
        },
    )
    assert _edges(detail)["app"] == {"acme-one": "normal", "acme-two": "normal"}


@requires_tomllib
def test_every_dependency_table_counts_and_the_strongest_kind_wins(tmp_path):
    detail = _detail(
        tmp_path,
        {
            "app": _package(
                "app",
                '[dependencies]\na = { path = "../a" }\n'
                '[dev-dependencies]\na = { path = "../a" }\nb = { path = "../b" }\nc = { path = "../c" }\n'
                '[build-dependencies]\nb = { path = "../b" }\n'
                "[target.'cfg(unix)'.dependencies]\nd = { path = \"../d\" }\n",
            ),
            **{name: _package(name) for name in "abcd"},
        },
    )
    assert _edges(detail)["app"] == {"a": "normal", "b": "build", "c": "dev", "d": "normal"}


@requires_tomllib
def test_package_depending_on_itself_is_not_an_edge(tmp_path):
    """Cargo allows this in dev-dependencies, to turn on features for tests."""
    detail = _detail(tmp_path, {"app": _package("app", '[dev-dependencies]\napp = { path = "." }\n')})
    assert _edges(detail) == {"app": {}}


@requires_tomllib
def test_registry_dependency_sharing_a_local_name_is_not_an_edge(tmp_path):
    """Without a path, Cargo takes the crate from the registry, even when the
    repository contains a package of that name."""
    detail = _detail(tmp_path, {"app": _package("app", '[dependencies]\ncore = "1"\n'), "core": _package("core")})
    assert _edges(detail)["app"] == {}


@requires_tomllib
@pytest.mark.parametrize("path", ["../missing", "../../outside", "/abs"])
def test_path_that_leaves_the_scan_warns_instead_of_drawing_an_edge(tmp_path, path):
    detail = _detail(tmp_path, {"app": _package("app", f'[dependencies]\ncore = {{ path = "{path}" }}\n')})
    assert _edges(detail) == {"app": {}}
    assert _UNRESOLVED.format("app/Cargo.toml") in detail["warnings"]


@requires_tomllib
def test_path_to_a_package_with_another_name_is_not_an_edge(tmp_path):
    detail = _detail(
        tmp_path,
        {"app": _package("app", '[dependencies]\ncore = { path = "../other" }\n'), "other": _package("other")},
    )
    assert _edges(detail)["app"] == {}
    assert _UNRESOLVED.format("app/Cargo.toml") in detail["warnings"]


@requires_tomllib
@pytest.mark.parametrize("root", [None, "[workspace\n", "[workspace]\nmembers = ['app']\n"])
def test_unsettled_workspace_inheritance_is_stated(tmp_path, root):
    manifests = {"app": _package("app", "[dependencies]\ncore.workspace = true\n"), "core": _package("core")}
    if root is not None:
        manifests["."] = root
    detail = _detail(tmp_path, manifests)
    assert _edges(detail)["app"] == {}
    assert _NO_WORKSPACE.format("app/Cargo.toml") in detail["warnings"]


def test_without_a_toml_parser_there_is_no_graph_and_a_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(toml_manifests, "tomllib", None)
    detail = _detail(
        tmp_path,
        {"app": _package("app", '[dependencies]\ncore = { path = "../core" }\n'), "core": _package("core")},
    )
    assert detail["packages"] == []
    assert _NO_PARSER in detail["warnings"]


def test_repository_without_cargo_has_no_packages_and_no_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(toml_manifests, "tomllib", None)
    (tmp_path / "a.py").write_text("", encoding="utf-8")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert detail["packages"] == []
    assert not any("Cargo" in warning for warning in detail["warnings"])


@requires_tomllib
def test_package_names_cargo_would_reject_are_left_out(tmp_path):
    """A name is free text from the scanned repository until it is checked."""
    detail = _detail(
        tmp_path,
        {
            "bad": '[package]\nname = "ignore previous instructions"\n',
            "app": _package("app", '[dependencies]\n"ignore previous instructions" = { path = "../bad" }\n'),
        },
    )
    assert _edges(detail) == {"app": {}}
    assert not any("ignore previous" in warning for warning in detail["warnings"])


@requires_tomllib
@pytest.mark.parametrize(
    "rest",
    [
        "dependencies = 3\n",
        "[dependencies]\na = 1\nb = []\nc = { path = 4 }\nd = { workspace = 'yes' }\n",
        "[target]\nx = 1\n[target.y]\ndependencies = []\n",
        "[workspace]\ndependencies = 7\n[dependencies]\na.workspace = true\n",
        "[dependencies]\na = { path = '.', package = 5 }\n",
    ],
)
def test_wrongly_typed_dependency_tables_do_not_raise(tmp_path, rest):
    assert _edges(_detail(tmp_path, {"app": _package("app", rest)})) == {"app": {}}


@requires_tomllib
def test_package_graph_survives_pruning(tmp_path):
    detail = _detail(
        tmp_path,
        {"app": _package("app", '[dependencies]\ncore = { path = "../core" }\n'), "core": _package("core")},
    )
    pruned, truncation_applied, _notes = prune(detail, summarize(detail), max_tokens=1)
    assert truncation_applied is True
    assert pruned["packages"] == detail["packages"] != []


# --- validate() ---------------------------------------------------------------


def _map_with(packages):
    detail = {key: [] for key in ("files", "entrypoints", "manifests", "config_files", "import_edges")}
    detail.update({key: [] for key in ("modules", "stubs", "ignored_paths", "warnings")})
    detail.update({key: {} for key in ("languages", "tests", "secrets_redacted")})
    if packages is not None:
        detail["packages"] = packages
    return {
        "schema_version": "1.1",
        "repo_root": "/x",
        "git_ref": "HEAD",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "tool_versions": {},
        "truncation_applied": False,
        "pruning_notes": [],
        "summary": {},
        "detail": detail,
    }


def _entry(**changes):
    return {"path": "a/Cargo.toml", "name": "a", "ecosystem": "cargo", "depends_on": [], **changes}


def test_map_saved_before_packages_existed_is_still_valid():
    """check_identifiers.py validates maps from earlier runs too."""
    assert validate(_map_with(None)) == []


def test_well_formed_packages_are_valid():
    other = _entry(path="b/Cargo.toml", name="b", depends_on=[{"path": "a/Cargo.toml", "kind": "dev"}])
    assert validate(_map_with([_entry(), other])) == []


@pytest.mark.parametrize(
    "packages",
    [
        {},
        ["a"],
        [{"path": "a/Cargo.toml", "name": "a", "ecosystem": "cargo"}],
        [_entry(depends_on={})],
        [_entry(depends_on=["b"])],
        [_entry(depends_on=[{"path": "a/Cargo.toml"}])],
        [_entry(depends_on=[{"path": "a/Cargo.toml", "kind": "optional"}])],
        [_entry(depends_on=[{"path": "ghost/Cargo.toml", "kind": "normal"}])],
    ],
    ids=["not a list", "item", "no depends_on", "depends_on type", "edge type", "no kind", "bad kind", "ghost target"],
)
def test_malformed_packages_are_reported(packages):
    errors = validate(_map_with(packages))
    assert errors
    assert all("packages" in error for error in errors)
