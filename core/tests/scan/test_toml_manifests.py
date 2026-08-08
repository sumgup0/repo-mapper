from repomapper.scan import manifests, toml_manifests
from repomapper.scan.manifests import parse_manifest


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


def test_pyproject_toml_pep735_dependency_groups_are_declared(tmp_path):
    """PEP 735 `[dependency-groups]` is the newer spelling of the same idea."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["click"]\n\n'
        "[dependency-groups]\n"
        'test = ["pytest", "coverage"]\n',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pyproject.toml")
    assert set(m["declared_dependencies"]) == {"click", "coverage", "pytest"}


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
        '[project]\nname = "demo"\ndependencies = ["click"]\n\n'
        "[project.optional-dependencies]\n"
        'weird = "not-a-list"\n',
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
