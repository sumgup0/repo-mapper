import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from repomapper.scan import secrets
from repomapper.scan.manifests import find_manifests, parse_manifest


def test_package_json(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"dependencies":{"react":"^18"},"devDependencies":{"jest":"^29"},"scripts":{"build":"vite"}}',
        encoding="utf-8",
    )
    m, _ = parse_manifest(tmp_path, "package.json")
    assert m["ecosystem"] == "npm"
    assert "react" in m["declared_dependencies"]
    assert "jest" in m["declared_dependencies"]
    assert m["scripts"] == {"build": "vite"}
    assert m["declared_dependencies"] == sorted(m["declared_dependencies"])


def test_package_json_no_scripts(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies":{"react":"^18"}}', encoding="utf-8")
    m, _ = parse_manifest(tmp_path, "package.json")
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
    m, _ = parse_manifest(tmp_path, "requirements.txt")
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
    m, _ = parse_manifest(tmp_path, "go.mod")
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
    m, _ = parse_manifest(tmp_path, "pom.xml")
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
    m, _ = parse_manifest(tmp_path, "pom.xml")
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
    m, warnings = parse_manifest(tmp_path, "pom.xml")
    elapsed = time.time() - start

    assert m["ecosystem"] == "maven"
    assert len(m["declared_dependencies"]) == n
    assert "com.example.group0:artifact-0" in m["declared_dependencies"]
    assert f"com.example.group{n - 1}:artifact-{n - 1}" in m["declared_dependencies"]
    assert m["declared_dependencies"] == sorted(m["declared_dependencies"])
    assert warnings == []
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
        f"r, w = parse_manifest(Path({str(tmp_path)!r}), 'pom.xml'); "
        "elapsed = time.perf_counter() - start; "
        "print('OK', r.get('declared_dependencies'), [str(x) for x in w]); print(elapsed)"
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
    assert "pom.xml: could not be parsed as XML" in result.stdout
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
    m, warnings = parse_manifest(tmp_path, "weird.manifest")
    assert m == {
        "path": "weird.manifest",
        "ecosystem": "unknown",
        "declared_dependencies": [],
        "scripts": {},
    }
    assert warnings == []


def test_malformed_package_json_does_not_raise(tmp_path):
    (tmp_path / "package.json").write_text("{not valid json", encoding="utf-8")
    m, warnings = parse_manifest(tmp_path, "package.json")
    assert m["ecosystem"] == "npm"
    assert m["declared_dependencies"] == []
    assert warnings


# Joined at run time so secret scanners watching this repository do not report it.
_FAKE_TOKEN = "ghs" + "_" + "a1B2" * 9


def _package_json(tmp_path, data):
    (tmp_path / "package.json").write_text(json.dumps(data), encoding="utf-8")
    return parse_manifest(tmp_path, "package.json")


def test_a_package_json_script_holding_a_recognized_credential_is_written_redacted(tmp_path):
    m, warnings = _package_json(
        tmp_path, {"scripts": {"deploy": f"curl -H 'X-Token: {_FAKE_TOKEN}' https://x.example"}}
    )

    assert "deploy" in m["scripts"]
    assert _FAKE_TOKEN not in m["scripts"]["deploy"]
    assert secrets._REDACTED_TOKEN.split("{", 1)[0] in m["scripts"]["deploy"]
    assert warnings == []


def test_a_clean_package_json_script_and_its_name_are_kept_unchanged(tmp_path):
    m, warnings = _package_json(tmp_path, {"scripts": {"test:unit:watch": "vitest --watch", "build": "tsc -b"}})

    assert m["scripts"] == {"test:unit:watch": "vitest --watch", "build": "tsc -b"}
    assert warnings == []


def test_package_json_script_values_that_are_not_one_line_of_text_are_left_out_and_counted(tmp_path):
    m, warnings = _package_json(
        tmp_path,
        {
            "scripts": {
                "number": 3,
                "list": ["vite"],
                "object": {"a": "b"},
                "multiline": "vite\nrm -rf /",
                "build": "vite",
            }
        },
    )

    assert m["scripts"] == {"build": "vite"}
    assert [str(w) for w in warnings] == ["package.json: 4 script(s) left out (not plain text)"]


def test_package_json_script_names_that_are_not_plain_are_left_out_and_counted(tmp_path):
    m, warnings = _package_json(tmp_path, {"scripts": {"has space": "vite", "build": "vite"}})

    assert m["scripts"] == {"build": "vite"}
    assert [str(w) for w in warnings] == ["package.json: 1 script(s) left out (not plain text)"]


def _package_json_with_a_nested_script(tmp_path, depth):
    text = '{"scripts": {"deep": ' + "[" * depth + "]" * depth + ', "build": "vite"}}'
    (tmp_path / "package.json").write_text(text, encoding="utf-8")
    return parse_manifest(tmp_path, "package.json")


def test_a_script_nested_too_deep_for_the_map_writer_is_left_out(tmp_path):
    # 1500 levels: every supported interpreter parses it (Python 3.12 on
    # Windows stops near 3000), and it is deeper than json.dumps(indent=2)
    # could write, which is how such a value used to end the scan.
    m, warnings = _package_json_with_a_nested_script(tmp_path, 1500)

    assert m["scripts"] == {"build": "vite"}
    assert [str(w) for w in warnings] == ["package.json: 1 script(s) left out (not plain text)"]


def test_a_script_nested_too_deep_for_the_parser_never_raises_and_never_enters_the_map(tmp_path):
    # Where the parser's own limit is reached the whole manifest is refused
    # with a warning, and where it is not the value is left out. Which one
    # depends on the interpreter, so only what both must guarantee is pinned.
    m, warnings = _package_json_with_a_nested_script(tmp_path, 100_000)

    assert "deep" not in m["scripts"]
    assert warnings


def test_package_json_dependency_names_that_are_not_plain_are_left_out_and_counted(tmp_path):
    m, warnings = _package_json(
        tmp_path,
        {
            "dependencies": {"react": "^18", "has space": "1", "bell\u0007": "1"},
            "devDependencies": {"@types/node": "^20", "a" * 201: "1", _FAKE_TOKEN: "1"},
        },
    )

    assert m["declared_dependencies"] == ["@types/node", "react"]
    assert [str(w) for w in warnings] == ["package.json: 4 dependency name(s) left out (not plain names)"]


def test_the_dependency_gate_also_applies_to_requirements_txt(tmp_path):
    (tmp_path / "requirements.txt").write_text(f"flask\n{_FAKE_TOKEN}==1.0\n", encoding="utf-8")

    m, warnings = parse_manifest(tmp_path, "requirements.txt")

    assert m["declared_dependencies"] == ["flask"]
    assert [str(w) for w in warnings] == ["requirements.txt: 1 dependency name(s) left out (not plain names)"]


def test_the_dependency_gate_also_applies_to_pom_xml(tmp_path):
    (tmp_path / "pom.xml").write_text(
        "<project><dependencies>"
        "<dependency><groupId>junit</groupId><artifactId>junit</artifactId></dependency>"
        "<dependency><groupId>org example</groupId><artifactId>x</artifactId></dependency>"
        "</dependencies></project>",
        encoding="utf-8",
    )

    m, warnings = parse_manifest(tmp_path, "pom.xml")

    assert m["declared_dependencies"] == ["junit:junit"]
    assert [str(w) for w in warnings] == ["pom.xml: 1 dependency name(s) left out (not plain names)"]


def test_the_dependency_gate_also_applies_to_pyproject_toml(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "x"\ndependencies = ["requests", "{"a" * 201}"]\n', encoding="utf-8"
    )

    m, warnings = parse_manifest(tmp_path, "pyproject.toml")

    assert m["declared_dependencies"] == ["requests"]
    assert [str(w) for w in warnings] == ["pyproject.toml: 1 dependency name(s) left out (not plain names)"]


def test_the_dependency_gate_also_applies_to_cargo_toml(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[dependencies]\nserde = "1"\n"has space" = "1"\n', encoding="utf-8")

    m, warnings = parse_manifest(tmp_path, "Cargo.toml")

    assert m["declared_dependencies"] == ["serde"]
    assert [str(w) for w in warnings] == ["Cargo.toml: 1 dependency name(s) left out (not plain names)"]


def test_the_gate_warning_names_the_manifest_by_its_scanned_path(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"dependencies": {"has space": "1"}}', encoding="utf-8")

    _, warnings = parse_manifest(tmp_path, "web/package.json")

    assert [str(w) for w in warnings] == ["web/package.json: 1 dependency name(s) left out (not plain names)"]


def _go_mod(tmp_path, lines):
    (tmp_path / "go.mod").write_text("\n".join(lines), encoding="utf-8")
    return parse_manifest(tmp_path, "go.mod")


def test_go_mod_with_two_require_blocks_lists_every_module_from_both(tmp_path):
    m, _ = _go_mod(
        tmp_path,
        [
            "module example.com/app",
            "",
            "go 1.22",
            "",
            "require (",
            "\tgithub.com/a/direct v1.0.0",
            "\tgithub.com/b/direct v1.1.0",
            ")",
            "",
            "require (",
            "\tgithub.com/c/indirect v0.1.0 // indirect",
            "\tgithub.com/d/indirect v0.2.0 // indirect",
            ")",
        ],
    )

    assert m["declared_dependencies"] == [
        "github.com/a/direct",
        "github.com/b/direct",
        "github.com/c/indirect",
        "github.com/d/indirect",
    ]


def test_go_mod_single_line_require_is_recorded(tmp_path):
    m, _ = _go_mod(tmp_path, ["module example.com/app", "require github.com/only/dep v1.0.0 // note"])

    assert m["declared_dependencies"] == ["github.com/only/dep"]


def test_go_mod_replace_and_exclude_blocks_contribute_no_dependencies(tmp_path):
    m, _ = _go_mod(
        tmp_path,
        [
            "module example.com/app",
            "replace (",
            "\tgithub.com/old/one v1.0.0 => github.com/new/one v1.0.1",
            "\tgithub.com/old/two => ../two",
            ")",
            "exclude (",
            "\tgithub.com/bad/one v1.2.3",
            ")",
            "replace github.com/x/y => ../y",
            "exclude github.com/z/w v0.0.1",
            "retract v1.0.0",
            "toolchain go1.22.1",
            "require github.com/real/dep v1.0.0",
        ],
    )

    assert m["declared_dependencies"] == ["github.com/real/dep"]


def test_go_mod_require_block_opened_without_a_space_is_read(tmp_path):
    m, _ = _go_mod(tmp_path, ["module example.com/app", "require(", "\tgithub.com/a/b v1.0.0", ")"])

    assert m["declared_dependencies"] == ["github.com/a/b"]


def test_go_mod_made_of_two_megabytes_of_require_openers_parses_quickly(tmp_path):
    (tmp_path / "go.mod").write_text("require(" * 250_000, encoding="utf-8")

    start = time.perf_counter()
    m, _ = parse_manifest(tmp_path, "go.mod")
    elapsed = time.perf_counter() - start

    assert "(" not in m["declared_dependencies"]
    assert elapsed < 1.0, f"go.mod took {elapsed:.2f}s"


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


_TINY_LIMIT = 64


def _over_and_at_limit_text():
    # A valid manifest body padded with a trailing comment to an exact size.
    return {
        "requirements.txt": lambda size: ("flask\n" + "#" * size)[:size],
        "go.mod": lambda size: ("module m\nrequire a.b/c v1\n//" + "x" * size)[:size],
        "pom.xml": lambda size: (
            (
                "<project><dependencies><dependency><groupId>g</groupId><artifactId>a</artifactId>"
                "</dependency></dependencies></project><!--" + "x" * size
            )[: size - 3]
            + "-->"
        ),
    }


def test_requirements_go_mod_and_pom_one_byte_over_the_read_limit_are_not_read_and_say_so(tmp_path, monkeypatch):
    from repomapper.scan import manifests

    monkeypatch.setattr(manifests, "MAX_READ_BYTES", 200)
    for name, body in _over_and_at_limit_text().items():
        (tmp_path / name).write_bytes(body(201).encode("ascii"))
        m, warnings = parse_manifest(tmp_path, name)
        assert m["declared_dependencies"] == [], name
        assert [str(w) for w in warnings] == [f"{name}: larger than the read limit, not read"], name


def test_requirements_go_mod_and_pom_of_exactly_the_read_limit_are_still_parsed(tmp_path, monkeypatch):
    from repomapper.scan import manifests

    monkeypatch.setattr(manifests, "MAX_READ_BYTES", 200)
    expected = {"requirements.txt": ["flask"], "go.mod": ["a.b/c"], "pom.xml": ["g:a"]}
    for name, body in _over_and_at_limit_text().items():
        data = body(200).encode("ascii")
        assert len(data) == 200
        (tmp_path / name).write_bytes(data)
        m, warnings = parse_manifest(tmp_path, name)
        assert m["declared_dependencies"] == expected[name], name
        assert warnings == [], name


def test_a_manifest_holding_a_nul_byte_is_not_read_as_text_and_says_so(tmp_path):
    (tmp_path / "requirements.txt").write_bytes(b"flask\n\x00django\n")
    m, warnings = parse_manifest(tmp_path, "requirements.txt")
    assert m["declared_dependencies"] == []
    assert [str(w) for w in warnings] == ["requirements.txt: not a text file, not read"]


def test_a_manifest_that_cannot_be_opened_keeps_the_could_not_read_message(tmp_path, monkeypatch):
    from repomapper.scan import manifests

    # The binary sniff already reports a missing file, so it is bypassed to reach the read itself.
    monkeypatch.setattr(manifests, "is_binary", lambda _path: False)
    m, warnings = parse_manifest(tmp_path, "requirements.txt")
    assert m == {
        "path": "requirements.txt",
        "ecosystem": "pip",
        "declared_dependencies": [],
        "scripts": {},
    }
    assert [str(w) for w in warnings] == ["requirements.txt: could not read manifest file"]


class _RecordingFile:
    """A file object that records the size of every ``read`` call."""

    def __init__(self, data: bytes, sizes: list[int]) -> None:
        self._data = data
        self._sizes = sizes

    def __enter__(self) -> "_RecordingFile":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        self._sizes.append(size)
        return self._data if size < 0 else self._data[:size]


def test_the_manifest_read_never_asks_for_more_than_the_limit_plus_one_byte(tmp_path, monkeypatch):
    from repomapper.scan import manifests

    (tmp_path / "requirements.txt").write_text("flask\n", encoding="utf-8")
    monkeypatch.setattr(manifests, "MAX_READ_BYTES", _TINY_LIMIT)
    sizes: list[int] = []
    # A fake ``open`` on the manifests module only; the binary sniff in fsutil keeps the real one.
    monkeypatch.setattr(manifests, "open", lambda *_args, **_kw: _RecordingFile(b"flask\n" * 100, sizes), raising=False)
    _, warnings = parse_manifest(tmp_path, "requirements.txt")
    assert sizes == [_TINY_LIMIT + 1]
    assert [str(w) for w in warnings] == ["requirements.txt: larger than the read limit, not read"]


def _pom_with_internal_dtd(body_attr: str) -> str:
    return textwrap.dedent(
        f"""\
        <?xml version="1.0"?>
        <!DOCTYPE project [
          <!ENTITY a0 "lol">
          <!ENTITY a1 "&a0;&a0;&a0;&a0;&a0;&a0;&a0;&a0;&a0;&a0;">
          <!ENTITY a2 "&a1;&a1;&a1;&a1;&a1;&a1;&a1;&a1;&a1;&a1;">
          <!ENTITY a3 "&a2;&a2;&a2;&a2;&a2;&a2;&a2;&a2;&a2;&a2;">
        ]>
        <project name="{body_attr}">
          <dependencies>
            <dependency>
              <groupId>g</groupId>
              <artifactId>a</artifactId>
            </dependency>
          </dependencies>
        </project>
        """
    )


def test_a_pom_whose_dtd_entity_is_expanded_in_an_attribute_value_is_refused_quickly(tmp_path):
    (tmp_path / "pom.xml").write_text(_pom_with_internal_dtd("&a3;"), encoding="utf-8")
    start = time.perf_counter()
    m, warnings = parse_manifest(tmp_path, "pom.xml")
    elapsed = time.perf_counter() - start
    assert m["declared_dependencies"] == []
    assert [str(w) for w in warnings] == ["pom.xml: could not be parsed as XML"]
    assert elapsed < 1.0


def test_a_pom_with_a_bare_doctype_line_is_refused(tmp_path):
    (tmp_path / "pom.xml").write_text(
        '<?xml version="1.0"?>\n<!DOCTYPE project>\n'
        "<project><dependencies><dependency><groupId>g</groupId><artifactId>a</artifactId>"
        "</dependency></dependencies></project>\n",
        encoding="utf-8",
    )
    m, warnings = parse_manifest(tmp_path, "pom.xml")
    assert m["declared_dependencies"] == []
    assert [str(w) for w in warnings] == ["pom.xml: could not be parsed as XML"]


def _requirements(tmp_path, text):
    (tmp_path / "requirements.txt").write_text(text, encoding="utf-8")
    return parse_manifest(tmp_path, "requirements.txt")


def test_requirements_lines_that_are_urls_declare_no_dependency_named_after_their_scheme(tmp_path):
    # A VCS or archive URL is not a name: reading "git" or "https" out of it would
    # make an unrelated "import git" look declared.
    m, _ = _requirements(tmp_path, "git+https://github.com/x/y.git#egg=y\nhttps://example.com/pkg-1.0.whl\nflask\n")
    assert m["declared_dependencies"] == ["flask"]


def test_requirements_local_paths_and_other_url_schemes_contribute_nothing(tmp_path):
    lines = ["./local-pkg", "../sibling", "/abs/path/pkg", "file:///tmp/x.whl", "svn+ssh://host/repo"]
    m, _ = _requirements(tmp_path, "\n".join(lines) + "\n")
    assert m["declared_dependencies"] == []


def test_requirements_pep508_direct_reference_still_yields_its_name(tmp_path):
    m, _ = _requirements(tmp_path, "requests @ https://example.com/requests.whl\n")
    assert m["declared_dependencies"] == ["requests"]


def test_requirements_ordinary_lines_keep_their_names(tmp_path):
    m, _ = _requirements(tmp_path, 'flask==2.0\nDjango>=4 ; python_version > "3.8"\nuvicorn[standard]\n')
    assert m["declared_dependencies"] == ["Django", "flask", "uvicorn"]


def test_requirements_starting_with_a_byte_order_mark_keeps_its_first_dependency(tmp_path):
    (tmp_path / "requirements.txt").write_bytes("\ufeffflask==2.0\nrequests\n".encode())
    m, _ = parse_manifest(tmp_path, "requirements.txt")
    assert m["declared_dependencies"] == ["flask", "requests"]


def test_go_mod_starting_with_a_byte_order_mark_keeps_its_first_dependency(tmp_path):
    (tmp_path / "go.mod").write_bytes("\ufeffrequire github.com/a/b v1.0.0\n".encode())
    m, _ = parse_manifest(tmp_path, "go.mod")
    assert m["declared_dependencies"] == ["github.com/a/b"]
