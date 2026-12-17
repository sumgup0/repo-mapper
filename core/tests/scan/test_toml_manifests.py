import pytest
from repomapper.scan import manifests, toml_manifests
from repomapper.scan.assemble import build_detail
from repomapper.scan.manifests import parse_manifest

# The exact-extraction tests below assert what the real TOML parser produces.
# Below Python 3.11 there is no stdlib tomllib and parse_manifest degrades to
# the documented best-effort fallback (see the toml_manifests module
# docstring), which recovers only the obvious top-level shapes -- so on the
# 3.9 runtime floor these tests would fail while the scanner behaves exactly
# as specified. The degraded contract has its own tests, which monkeypatch
# tomllib away so they run on every interpreter (see
# test_grouped_dependency_tables_degrade_to_top_level_deps_without_tomllib
# and the *_without_tomllib_falls_back pair).
requires_tomllib = pytest.mark.skipif(
    toml_manifests.tomllib is None,
    reason="exact TOML extraction requires stdlib tomllib (3.11+)",
)


def test_pyproject_toml_pep621_dependencies(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["click>=8", "requests"]\n',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert m["ecosystem"] == "pypi"
    assert "click" in m["declared_dependencies"]
    assert "requests" in m["declared_dependencies"]
    assert m["declared_dependencies"] == sorted(m["declared_dependencies"])


@requires_tomllib
def test_pyproject_toml_optional_dependency_extras_are_declared(tmp_path):
    """A package under `[project.optional-dependencies]` is declared -- just
    conditionally installed. Omitting extras made every test-only import
    (pytest and friends) read as an unaccounted-for `unresolved` edge on a
    repo with a large test tree."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["click>=8"]\n\n'
        "[project.optional-dependencies]\n"
        'dev = ["pytest>=8", "ruff"]\n'
        'docs = ["sphinx"]\n',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert set(m["declared_dependencies"]) == {"click", "pytest", "ruff", "sphinx"}


@requires_tomllib
def test_pyproject_toml_pep735_dependency_groups_are_declared(tmp_path):
    """PEP 735 `[dependency-groups]` is the newer spelling of the same idea."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["click"]\n\n[dependency-groups]\ntest = ["pytest", "coverage"]\n',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert set(m["declared_dependencies"]) == {"click", "coverage", "pytest"}


@requires_tomllib
def test_pyproject_toml_poetry_dev_group_dependencies_are_declared(tmp_path):
    """Poetry's equivalent: `[tool.poetry.group.<name>.dependencies]`."""
    (tmp_path / "pyproject.toml").write_text(
        "[tool.poetry.dependencies]\npython = '^3.12'\nclick = '^8.0'\n\n"
        "[tool.poetry.group.dev.dependencies]\npytest = '^8.0'\n",
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert set(m["declared_dependencies"]) == {"click", "pytest"}


def test_optional_dependency_groups_tolerate_junk_shapes(tmp_path):
    """A group whose value is not a list of strings must not raise -- the
    same never-raise contract the rest of this parser holds to."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["click"]\n\n[project.optional-dependencies]\nweird = "not-a-list"\n',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert m["declared_dependencies"] == ["click"]


def test_pyproject_toml_poetry_dependencies(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.poetry]",
                'name = "demo"',
                "",
                "[tool.poetry.dependencies]",
                'python = "^3.9"',
                'click = "^8.0"',
                'requests = {version = "^2.25", extras = ["security"]}',
            ]
        ),
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert m["ecosystem"] == "pypi"
    assert "click" in m["declared_dependencies"]
    assert "requests" in m["declared_dependencies"]
    assert "python" not in m["declared_dependencies"]


def test_cargo_toml_dependencies(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        "\n".join(
            [
                "[package]",
                'name = "demo"',
                "",
                "[dependencies]",
                'serde = "1.0"',
                'tokio = { version = "1", features = ["full"] }',
            ]
        ),
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "Cargo.toml")
    assert m["ecosystem"] == "cargo"
    assert m["declared_dependencies"] == ["serde", "tokio"]


def test_pyproject_toml_without_tomllib_falls_back(tmp_path, monkeypatch):
    """When tomllib is unavailable, a best-effort regex parser still finds obvious deps."""
    monkeypatch.setattr(toml_manifests, "tomllib", None)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["click>=8", "requests"]\n',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert m["ecosystem"] == "pypi"
    assert "click" in m["declared_dependencies"]
    assert "requests" in m["declared_dependencies"]
    assert m["confidence"] == "low"
    assert m["warnings"] == ["TOML parsed without tomllib (best-effort)"]


def test_cargo_toml_without_tomllib_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(toml_manifests, "tomllib", None)
    (tmp_path / "Cargo.toml").write_text(
        "\n".join(
            [
                "[dependencies]",
                'serde = "1.0"',
                'tokio = { version = "1", features = ["full"] }',
            ]
        ),
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "Cargo.toml")
    assert m["ecosystem"] == "cargo"
    assert "serde" in m["declared_dependencies"]
    assert "tokio" in m["declared_dependencies"]
    assert m["confidence"] == "low"
    assert m["warnings"] == ["TOML parsed without tomllib (best-effort)"]


@pytest.mark.parametrize("header", ["[[bin]]", "[features] # optional", '[target."cfg(unix)".dependencies]'])
def test_cargo_fallback_stops_at_the_next_table_whatever_its_header(tmp_path, monkeypatch, header):
    """Keys of a following table are not dependencies. An array-of-tables
    header used to be missed, so a [[bin]]'s `name` and `path` were reported
    as declared crates."""
    monkeypatch.setattr(toml_manifests, "tomllib", None)
    (tmp_path / "Cargo.toml").write_text(
        f'[dependencies]\nserde = "1.0"\n\n{header}\nname = "tool"\npath = "tool.rs"\n',
        encoding="utf-8",
    )
    assert parse_manifest(tmp_path, "Cargo.toml")["declared_dependencies"] == ["serde"]


# One fixture per grouped-dependency-table spelling the real parser handles
# (the three @requires_tomllib tests above), each with "click" as its only
# top-level dependency.
_GROUPED_TABLE_FIXTURES = {
    "project.optional-dependencies": (
        '[project]\nname = "demo"\ndependencies = ["click>=8"]\n\n'
        "[project.optional-dependencies]\n"
        'dev = ["pytest>=8", "ruff"]\n'
        'docs = ["sphinx"]\n'
    ),
    "dependency-groups": (
        '[project]\nname = "demo"\ndependencies = ["click"]\n\n[dependency-groups]\ntest = ["pytest", "coverage"]\n'
    ),
    "tool.poetry.group": (
        "[tool.poetry.dependencies]\npython = '^3.12'\nclick = '^8.0'\n\n"
        "[tool.poetry.group.dev.dependencies]\npytest = '^8.0'\n"
    ),
}


@pytest.mark.parametrize("spelling", sorted(_GROUPED_TABLE_FIXTURES))
def test_grouped_dependency_tables_degrade_to_top_level_deps_without_tomllib(tmp_path, monkeypatch, spelling):
    """The best-effort fallback recovers only the obvious top-level shapes:
    grouped dependency tables are dropped, never guessed at, and the parse
    says how much to trust it (confidence low plus a warning). This is the
    under-extract direction the toml_manifests module docstring promises,
    and it is what a scan on the 3.9 runtime floor actually produces."""
    monkeypatch.setattr(toml_manifests, "tomllib", None)
    (tmp_path / "pyproject.toml").write_text(_GROUPED_TABLE_FIXTURES[spelling], encoding="utf-8")
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert set(m["declared_dependencies"]) == {"click"}
    assert m["confidence"] == "low"
    assert m["warnings"] == ["TOML parsed without tomllib (best-effort)"]


def test_find_manifests_still_includes_toml():
    files = ["pyproject.toml", "Cargo.toml", "a.py"]
    found = manifests.find_manifests(files)
    assert "pyproject.toml" in found
    assert "Cargo.toml" in found


def test_malformed_pyproject_toml_does_not_raise(tmp_path):
    (tmp_path / "pyproject.toml").write_text("this is [not valid toml", encoding="utf-8")
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert m["ecosystem"] == "pypi"
    assert m["declared_dependencies"] == []
    assert "warnings" in m


# --- Hostile manifests ---------------------------------------------------------
#
# A scanned repository is untrusted, and tomllib is not hardened against it: the
# memory it needs grows with the square of a dotted key's length (an 8 KB key
# took 65 MB, measured 2026-12-17), and deep nesting or a huge integer raises
# something other than TOMLDecodeError. None of these may stop a scan.

_DEPENDENCIES = {
    "Cargo.toml": '[dependencies]\nserde = "1"\n',
    "pyproject.toml": '[project]\ndependencies = ["serde"]\n',
}


def _parse_both(tmp_path, extra, *, first=False):
    """Parse each TOML manifest kind with ``extra`` added, and return
    {name: (dependencies, warnings)}."""
    results = {}
    for name, text in _DEPENDENCIES.items():
        (tmp_path / name).write_text(extra + text if first else text + extra, encoding="utf-8")
        manifest = parse_manifest(tmp_path, name)
        results[name] = (manifest["declared_dependencies"], manifest.get("warnings", []))
    return results


_REFUSED = {name: ([], [f"{name} could not be parsed as TOML"]) for name in _DEPENDENCIES}
_ACCEPTED = {name: (["serde"], []) for name in _DEPENDENCIES}


@requires_tomllib
@pytest.mark.parametrize(
    "template",
    ["[t]\n{} = 1\n", "[{}]\n", "[[{}]]\n", "[t]\nx = {{ {} = 1 }}\n", "[t]\nx = {{ z = 1, {} = 1 }}\n"],
    ids=["key", "table", "array of tables", "inline table", "later in an inline table"],
)
@pytest.mark.parametrize("part", ["a", '"a.b"', "'a'"], ids=["bare", "quoted", "literal"])
@pytest.mark.parametrize("separator", [".", " . "])
def test_key_with_too_many_parts_is_refused_before_parsing(tmp_path, template, part, separator):
    limit = toml_manifests.MAX_KEY_PARTS
    assert _parse_both(tmp_path, template.format(separator.join([part] * (limit + 1)))) == _REFUSED
    assert _parse_both(tmp_path, template.format(separator.join([part] * limit))) == _ACCEPTED


@requires_tomllib
@pytest.mark.parametrize(
    "extra",
    [
        "x = '" + "a." * 100 + "a'\n",
        'x = "\\"' + "a." * 100 + 'a"\n',
        'x = """\n' + "a." * 100 + 'a\n"""\n',
        "x = '''\n" + "a." * 100 + "a\n'''\n",
        "# " + "a." * 100 + "a\n",
        "# don't count \"this\n" + "# a" + ".a" * 100 + "\n",
        "x = [" + '"1.2.3", ' * 100 + "]\n",
        "x = [" + "1.5, " * 100 + "]\n",
        "".join(f"k{i}.a.b = 1\n" for i in range(100)),
    ],
    ids=[
        "literal",
        "basic",
        "multi-line",
        "multi-line literal",
        "comment",
        "quotes in comment",
        "array",
        "floats",
        "many",
    ],
)
def test_dots_outside_one_key_do_not_count(tmp_path, extra):
    assert _parse_both(tmp_path, "\n[t]\n" + extra) == _ACCEPTED


@requires_tomllib
@pytest.mark.parametrize(
    "value",
    ["[" * 5000 + "]" * 5000, "{a=" * 5000 + "1" + "}" * 5000, "9" * 5000],
    ids=["nested arrays", "nested tables", "huge integer"],
)
def test_value_that_breaks_the_parser_does_not_raise(tmp_path, value):
    assert _parse_both(tmp_path, f"\n[t]\nx = {value}\n") == _REFUSED


@requires_tomllib
def test_manifest_over_the_size_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(toml_manifests, "MAX_READ_BYTES", 60)
    assert _parse_both(tmp_path, "") == _ACCEPTED
    assert _parse_both(tmp_path, "#" * 60) == _REFUSED


@requires_tomllib
def test_byte_order_mark_is_accepted(tmp_path):
    assert _parse_both(tmp_path, "﻿", first=True) == _ACCEPTED


@requires_tomllib
def test_hostile_manifest_does_not_cost_the_rest_of_the_map(tmp_path):
    nested = "x = " + "[" * 5000 + "]" * 5000 + "\n"
    for name, text in {
        "a/Cargo.toml": nested,
        "b/pyproject.toml": nested,
        "c/Cargo.toml": _DEPENDENCIES["Cargo.toml"],
    }.items():
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "a" / "src").mkdir()
    (tmp_path / "a" / "src" / "main.rs").write_text("", encoding="utf-8")

    detail = build_detail(tmp_path, "HEAD", plain_dir=True)

    assert {m["path"]: m["declared_dependencies"] for m in detail["manifests"]} == {
        "a/Cargo.toml": [],
        "b/pyproject.toml": [],
        "c/Cargo.toml": ["serde"],
    }
    assert [entry["path"] for entry in detail["entrypoints"]] == ["a/src/main.rs"]
