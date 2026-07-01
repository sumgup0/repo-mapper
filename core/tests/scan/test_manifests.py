from repomapper.scan.manifests import find_manifests, parse_manifest


def test_package_json(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"dependencies":{"react":"^18"},"devDependencies":{"jest":"^29"},'
        '"scripts":{"build":"vite"}}',
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "package.json")
    assert m["ecosystem"] == "npm"
    assert "react" in m["declared_dependencies"]
    assert "jest" in m["declared_dependencies"]
    assert m["scripts"] == {"build": "vite"}
    assert m["declared_dependencies"] == sorted(m["declared_dependencies"])


def test_package_json_no_scripts(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies":{"react":"^18"}}', encoding="utf-8")
    m = parse_manifest(tmp_path, "package.json")
    assert m["scripts"] == {}


def test_requirements_txt(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "\n".join(
            [
                "flask==2.0.1",
                "# a comment",
                "",
                "requests[security]>=2.25,<3",
                "-e .",
                "-r other-requirements.txt",
                "--index-url https://example.com/simple",
                "click",
            ]
        ),
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "requirements.txt")
    assert m["ecosystem"] == "pip"
    assert m["declared_dependencies"] == ["click", "flask", "requests"]


def test_go_mod_require_block_and_single_line(tmp_path):
    (tmp_path / "go.mod").write_text(
        "\n".join(
            [
                "module example.com/myapp",
                "",
                "go 1.21",
                "",
                "require (",
                "\tgithub.com/foo/bar v1.2.3",
                "\tgithub.com/baz/qux v0.0.1",
                ")",
                "",
                "require github.com/single/dep v1.0.0",
            ]
        ),
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "go.mod")
    assert m["ecosystem"] == "go"
    assert m["declared_dependencies"] == [
        "github.com/baz/qux",
        "github.com/foo/bar",
        "github.com/single/dep",
    ]


def test_pom_xml_single_dependency(tmp_path):
    (tmp_path / "pom.xml").write_text(
        """<?xml version="1.0"?>
<project>
  <dependencies>
    <dependency>
      <groupId>org.springframework</groupId>
      <artifactId>spring-core</artifactId>
      <version>5.3.0</version>
    </dependency>
  </dependencies>
</project>
""",
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pom.xml")
    assert m["ecosystem"] == "maven"
    assert m["declared_dependencies"] == ["org.springframework:spring-core"]


def test_pom_xml_multiple_dependencies_with_namespace(tmp_path):
    (tmp_path / "pom.xml").write_text(
        """<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <dependencies>
    <dependency>
      <groupId>org.springframework</groupId>
      <artifactId>spring-core</artifactId>
    </dependency>
    <dependency>
      <groupId>junit</groupId>
      <artifactId>junit</artifactId>
    </dependency>
  </dependencies>
</project>
""",
        encoding="utf-8",
    )
    m = parse_manifest(tmp_path, "pom.xml")
    assert m["ecosystem"] == "maven"
    assert m["declared_dependencies"] == ["junit:junit", "org.springframework:spring-core"]


def test_unknown_manifest_does_not_raise(tmp_path):
    (tmp_path / "weird.manifest").write_text("nonsense", encoding="utf-8")
    m = parse_manifest(tmp_path, "weird.manifest")
    assert m == {
        "path": "weird.manifest",
        "ecosystem": "unknown",
        "declared_dependencies": [],
        "scripts": {},
    }


def test_malformed_package_json_does_not_raise(tmp_path):
    (tmp_path / "package.json").write_text("{not valid json", encoding="utf-8")
    m = parse_manifest(tmp_path, "package.json")
    assert m["ecosystem"] == "npm"
    assert m["declared_dependencies"] == []
    assert "warnings" in m


def test_find_manifests():
    files = [
        "src/a.py",
        "package.json",
        "backend/requirements.txt",
        "backend/requirements-dev.txt",
        "go.mod",
        "pom.xml",
        "pyproject.toml",
        "Cargo.toml",
        "README.md",
    ]
    found = find_manifests(files)
    assert found == sorted(found)
    assert "package.json" in found
    assert "backend/requirements.txt" in found
    assert "backend/requirements-dev.txt" in found
    assert "go.mod" in found
    assert "pom.xml" in found
    assert "pyproject.toml" in found
    assert "Cargo.toml" in found
    assert "src/a.py" not in found
    assert "README.md" not in found
