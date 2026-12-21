import subprocess
import sys
import textwrap
import time
from pathlib import Path

from repomapper.scan.manifests import find_manifests, parse_manifest


def test_package_json(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"dependencies":{"react":"^18"},"devDependencies":{"jest":"^29"},"scripts":{"build":"vite"}}',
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


def test_pom_xml_many_dependencies_parses_correctly_and_quickly(tmp_path):
    # Happy-path regression guard for the O(n^2) entity-expansion fix in
    # _extract_pom_dependencies: a large *legitimate* pom.xml (many real
    # dependencies, no entity trickery) must still parse correctly and fast
    # through the same code path that now defends against "billion laughs"
    # payloads. This proves the fix (list-append + single join per element)
    # doesn't regress the ordinary case it has to run on every time.
    n = 500
    deps_xml = "\n".join(
        f"""    <dependency>
      <groupId>com.example.group{i}</groupId>
      <artifactId>artifact-{i}</artifactId>
      <version>1.{i}.0</version>
    </dependency>"""
        for i in range(n)
    )
    pom_text = f"""<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <dependencies>
{deps_xml}
  </dependencies>
</project>
"""
    (tmp_path / "pom.xml").write_text(pom_text, encoding="utf-8")

    start = time.time()
    m = parse_manifest(tmp_path, "pom.xml")
    elapsed = time.time() - start

    assert m["ecosystem"] == "maven"
    assert len(m["declared_dependencies"]) == n
    assert "com.example.group0:artifact-0" in m["declared_dependencies"]
    assert f"com.example.group{n - 1}:artifact-{n - 1}" in m["declared_dependencies"]
    assert m["declared_dependencies"] == sorted(m["declared_dependencies"])
    assert "warnings" not in m
    # Generous ceiling: this should take single-digit milliseconds. A few
    # seconds would indicate a real performance regression, not test flakes.
    assert elapsed < 2.0, f"pom.xml with {n} dependencies took {elapsed:.3f}s (expected << 1s)"


def test_pom_xml_billion_laughs_in_groupid_does_not_hang(tmp_path):
    # Regression test for a real DoS: a "billion laughs" entity-expansion
    # payload placed inside <groupId> (exactly where real dependency data
    # lives) used to hang _extract_pom_dependencies, because character data
    # was accumulated via repeated string concatenation on every char_data
    # callback -- expat delivers an expanding entity's content in hundreds
    # of thousands of small chunks, so that concatenation was O(n^2) in the
    # accumulated length. The byte-budget check existed but ran too late to
    # prevent the quadratic accumulation from already happening.
    #
    # This test runs the actual parse in a *subprocess* with a hard
    # wall-clock timeout (subprocess.run(..., timeout=...)), so that if this
    # regression is ever reintroduced and genuinely hangs, the test suite
    # fails fast and cleanly via subprocess.TimeoutExpired instead of
    # hanging indefinitely. That outer timeout is a safety net, not the
    # primary check: on this payload, the pre-fix code doesn't hang forever,
    # it just takes ~1.7-1.9s (bounded by the existing 2 MB byte cap plus
    # modern expat's own amplification guard) versus ~0.01-0.06s post-fix --
    # a >30x gap. The `elapsed < 1.0` assertion below is what actually
    # catches a reintroduced O(n^2) regression; the 10s subprocess timeout
    # only guards against something even worse (e.g. an uncapped hang).
    pom = tmp_path / "pom.xml"
    # The a0 leaf is spelled as a repeat expression rather than inline so the
    # source line stays inside the 120-char lint limit. The emitted XML is
    # byte-for-byte what it always was; the payload's size is what makes the
    # expansion expensive, so do not shrink it.
    leaf = "a" * 126
    pom.write_text(
        textwrap.dedent(
            f"""\
            <?xml version="1.0"?>
            <!DOCTYPE project [
              <!ENTITY a0 "{leaf}">
              <!ENTITY a1 "&a0;&a0;&a0;&a0;&a0;&a0;&a0;&a0;&a0;&a0;">
              <!ENTITY a2 "&a1;&a1;&a1;&a1;&a1;&a1;&a1;&a1;&a1;&a1;">
              <!ENTITY a3 "&a2;&a2;&a2;&a2;&a2;&a2;&a2;&a2;&a2;&a2;">
              <!ENTITY a4 "&a3;&a3;&a3;&a3;&a3;&a3;&a3;&a3;&a3;&a3;">
              <!ENTITY a5 "&a4;&a4;&a4;&a4;&a4;&a4;&a4;&a4;&a4;&a4;">
              <!ENTITY a6 "&a5;&a5;&a5;&a5;&a5;&a5;&a5;&a5;&a5;&a5;">
            ]>
            <project>
              <dependencies>
                <dependency>
                  <groupId>&a6;</groupId>
                  <artifactId>evil</artifactId>
                </dependency>
              </dependencies>
            </project>
            """
        ),
        encoding="utf-8",
    )

    # `core/` must be importable as the parent of the `repomapper` package.
    # From this file (core/tests/scan/test_manifests.py), that's two levels
    # up from the `tests` directory -- mirrors how core/tests/conftest.py
    # computes the same path (Path(__file__).resolve().parent.parent), just
    # one directory deeper since this file lives in tests/scan/ not tests/.
    core_dir = Path(__file__).resolve().parents[2]
    script = (
        f"import sys; sys.path.insert(0, {str(core_dir)!r}); "
        "from repomapper.scan.manifests import parse_manifest; "
        "from pathlib import Path; import time; start = time.perf_counter(); "
        f"r = parse_manifest(Path({str(tmp_path)!r}), 'pom.xml'); "
        "elapsed = time.perf_counter() - start; "
        "print('OK', r.get('declared_dependencies'), r.get('warnings')); print(elapsed)"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,  # hard cap: a genuine hang must fail fast, not block the suite
    )

    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert result.stdout.startswith("OK"), f"stdout: {result.stdout!r}"
    # The malicious groupId must not produce a dependency: parsing should
    # abort via _XmlExpansionLimitExceeded and degrade to the standard
    # empty-plus-warning shape, same as any other unparsable pom.xml.
    assert "[]" in result.stdout, f"expected no declared_dependencies, got: {result.stdout!r}"
    assert "pom.xml could not be parsed as XML" in result.stdout
    # The real regression guard: fixed code finishes in ~0.01-0.06s, pre-fix
    # code takes ~1.7-1.9s on this payload. Timed inside the subprocess, so a
    # slow interpreter start is not mistaken for a slow parse.
    elapsed = float(result.stdout.splitlines()[-1])
    assert elapsed < 1.0, (
        f"parse took {elapsed:.3f}s -- expected "
        "well under 1s; this likely means the O(n^2) entity-expansion "
        "regression has returned"
    )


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
