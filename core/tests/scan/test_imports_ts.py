"""TypeScript edges inside a whole scan. The accelerator is a fake here, so these
run on every interpreter; ``test_ts_accelerator.py`` covers the real one."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from repomapper.scan.assemble import build_detail, build_map, estimate_tokens
from repomapper.scan.fsutil import MAX_EDGES_PER_FILE
from repomapper.scan.imports_ts import (
    MAX_EXPORT_CHARACTERS_PER_SCAN,
    MAX_EXPORTS_PER_FILE,
    MAX_EXPORTS_PER_SCAN,
    scan_typescript,
)
from repomapper.scan.ts_accelerator import Extraction, ExtractionFailed, TsAccelerator, detect_ts_accelerator

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_repo_map.py"
_GENERIC = (
    "cross-language import resolution not implemented: import edges come only from Python and Go, "
    "and from TypeScript and JavaScript when their optional parser runs"
)
_COMPONENTS = "imports inside single-file components (.svelte, .vue, .astro) not extracted"
_HAS_ACCELERATOR = detect_ts_accelerator()[0] is not None
if not _HAS_ACCELERATOR and os.environ.get("REPO_MAPPER_REQUIRE_ACCELERATOR"):
    raise RuntimeError("REPO_MAPPER_REQUIRE_ACCELERATOR is set, but the accelerator is unavailable")
requires_tree_sitter = pytest.mark.skipif(not _HAS_ACCELERATOR, reason="optional tree-sitter packages not installed")


def _fake_extract(source, is_tsx):
    """Finds ``import "x"`` by regex. Good enough for a fake, and exactly what
    the real one must not do."""
    found = re.findall(r'import "([^"]*)"', source.decode("utf-8"))
    usual = [specifier for specifier in found if "://" not in specifier]
    return Extraction(usual, len(found) - len(usual), b"SYNTAX ERROR" in source)


_FAKE = TsAccelerator({"tree_sitter": "0.27.0", "tree_sitter_typescript": "0.23.2"}, _fake_extract)


def _write(root, files):
    for relpath, content in files.items():
        path = root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _detail(root, files, accelerator=_FAKE, unavailable=""):
    _write(root, files)
    return build_detail(root, "HEAD", plain_dir=True, ts_accelerator=accelerator, ts_unavailable=unavailable)


def _typescript(detail):
    return [edge for edge in detail["import_edges"] if edge["lang"] == "typescript"]


def test_relative_import_becomes_a_complete_edge(tmp_path):
    detail = _detail(tmp_path, {"src/a.ts": 'import "./lib/b.js";', "src/lib/b.ts": ""})
    assert _typescript(detail) == [
        {
            "from_path": "src/a.ts",
            "to_path": "src/lib/b.ts",
            "raw_specifier": "./lib/b.js",
            "lang": "typescript",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]
    assert detail["warnings"] == []


def test_package_json_files_are_used_as_evidence(tmp_path):
    files = {
        "package.json": '{"devDependencies": {"zod": "4"}, "imports": {"#x/*": "./src/*"}}',
        "src/a.ts": 'import "zod"; import "left-pad"; import "node:fs"; import "#x/b.ts";',
        "src/b.ts": "",
    }
    found = {
        edge["raw_specifier"]: (edge["resolution"], edge["to_path"]) for edge in _typescript(_detail(tmp_path, files))
    }
    assert found == {
        "zod": ("third_party", None),
        "left-pad": ("unresolved", None),
        "node:fs": ("external", None),
        "#x/b.ts": ("resolved", "src/b.ts"),
    }


@pytest.mark.parametrize("reason", ["not installed", "disabled by --no-accelerators"])
def test_without_the_accelerator_the_gap_is_stated(tmp_path, reason):
    detail = _detail(tmp_path, {"src/a.ts": 'import "./b";', "src/b.ts": ""}, None, reason)
    assert _typescript(detail) == []
    assert detail["warnings"] == [f"typescript imports not extracted (tree-sitter accelerator {reason})"]


def test_no_typescript_means_nothing_to_say(tmp_path):
    assert _detail(tmp_path, {"a.py": ""}, None, "not installed")["warnings"] == []


def test_callers_that_do_not_ask_for_typescript_are_told_so(tmp_path):
    _write(tmp_path, {"a.ts": ""})
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    assert detail["warnings"] == ["typescript imports not extracted (tree-sitter accelerator not requested)"]


def test_edges_of_both_languages_are_sorted_together(tmp_path):
    files = {"b.py": "import os\n", "a.ts": 'import "./z"; import "./c";', "c.ts": 'import "./a";', "z.ts": ""}
    edges = _detail(tmp_path, files)["import_edges"]
    order = [(edge["from_path"], edge["raw_specifier"]) for edge in edges]
    assert order == [("a.ts", "./c"), ("a.ts", "./z"), ("b.py", "os"), ("c.ts", "./a")]


def test_each_statement_is_an_edge(tmp_path):
    files = {"a.ts": 'import "./b"; import "./b";', "b.ts": ""}
    assert len(_typescript(_detail(tmp_path, files))) == 2


def test_own_packages_and_aliases_are_counted_in_one_warning(tmp_path):
    files = {
        "packages/core/package.json": '{"name": "@acme/core"}',
        "packages/api/package.json": '{"dependencies": {"@acme/core": "workspace:*"}}',
        "packages/api/a.ts": 'import "@acme/core"; import "@/lib/x"; import "@/lib/y";',
    }
    detail = _detail(tmp_path, files)
    assert {(edge["resolution"], edge["confidence"]) for edge in _typescript(detail)} == {("unresolved", "low")}
    assert detail["warnings"] == [
        "typescript imports left unresolved: 1 naming a package of this repository, 2 using a path or build-tool alias"
    ]


def test_workspace_package_with_a_scanned_entry_becomes_a_resolved_edge(tmp_path):
    """R14 (2026-12-18). Only the import it cannot follow is left in the warning."""
    files = {
        "packages/core/package.json": '{"name": "@acme/core", "main": "./src/index.ts"}',
        "packages/core/src/index.ts": "",
        "packages/api/a.ts": 'import "@acme/core"; import "@acme/core/sub";',
    }
    detail = _detail(tmp_path, files)
    edges = {edge["raw_specifier"]: edge for edge in _typescript(detail)}
    assert edges["@acme/core"]["to_path"] == "packages/core/src/index.ts"
    assert (edges["@acme/core"]["resolution"], edges["@acme/core"]["confidence"]) == ("resolved", "high")
    assert (edges["@acme/core/sub"]["resolution"], edges["@acme/core/sub"]["confidence"]) == ("unresolved", "low")
    assert detail["warnings"] == [
        "typescript imports left unresolved: 1 naming a package of this repository, 0 using a path or build-tool alias"
    ]


def test_parse_errors_and_left_out_imports_are_stated_per_file(tmp_path):
    files = {"a.ts": 'import "./b"; SYNTAX ERROR', "b.ts": 'import "https://user:hunter2@example.com/x.js";'}
    detail = _detail(tmp_path, files)
    assert detail["warnings"] == [
        "a.ts: typescript parse errors, imports after the first one were left out",
        "b.ts: 1 typescript import(s) left out because the specifier is not a plain path or name",
    ]
    assert len(_typescript(detail)) == 1
    assert "hunter2" not in json.dumps(detail)


@pytest.mark.parametrize("accelerator", [_FAKE, None])
@pytest.mark.parametrize("name", ["App.svelte", "App.vue", "page.astro"])
def test_single_file_components_are_stated_as_not_read(tmp_path, accelerator, name):
    files = {name: '<script lang="ts">import "./a";</script>', "a.ts": ""}
    detail = _detail(tmp_path, files, accelerator, "not installed")
    assert _COMPONENTS in detail["warnings"]
    assert _typescript(detail) == []


def test_unreadable_files_are_named_and_the_rest_is_kept(tmp_path):
    _write(tmp_path, {"a.ts": 'import "./b";', "b.ts": ""})
    (tmp_path / "bin.ts").write_bytes(b"\x00\x01")
    edges, warnings, _ = scan_typescript(tmp_path, ["a.ts", "b.ts", "bin.ts", "gone.ts"], _FAKE, "")
    assert [edge["to_path"] for edge in edges] == ["b.ts"]
    assert [str(w) for w in warnings] == [
        "bin.ts: could not be read, typescript imports not extracted",
        "gone.ts: could not be read, typescript imports not extracted",
    ]


def test_file_the_parser_fails_on_is_stated_and_the_rest_is_kept(tmp_path):
    def extract(source, is_tsx):
        if source.startswith(b"BAD"):
            raise ExtractionFailed("the typescript parser failed")
        return _fake_extract(source, is_tsx)

    _write(tmp_path, {"a.ts": "BAD", "b.ts": 'import "./c";', "c.ts": ""})
    edges, warnings, _ = scan_typescript(tmp_path, ["a.ts", "b.ts", "c.ts"], TsAccelerator({}, extract), "")
    assert [edge["to_path"] for edge in edges] == ["c.ts"]
    assert [str(w) for w in warnings] == ["a.ts: the typescript parser failed, imports not extracted"]


def test_file_cut_off_at_the_read_limit_is_stated(tmp_path, monkeypatch):
    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_READ_BYTES", 14)
    _write(tmp_path, {"a.ts": 'import "./b";\nimport "./c";', "b.ts": ""})
    edges, warnings, _ = scan_typescript(tmp_path, ["a.ts", "b.ts"], _FAKE, "")
    assert [edge["raw_specifier"] for edge in edges] == ["./b"]
    assert [str(w) for w in warnings] == ["a.ts: typescript parse errors, imports after the first one were left out"]


def test_only_tsx_and_javascript_files_use_the_tsx_grammar(tmp_path):
    seen = {}

    def extract(source, is_tsx):
        seen[source] = is_tsx
        return Extraction([], 0, False)

    _detail(tmp_path, {"a.ts": "1", "b.tsx": "2", "c.d.ts": "3", "d.js": "4"}, TsAccelerator({}, extract))
    assert seen == {b"1": False, b"2": True, b"3": False, b"4": True}


def test_generic_warning_stays_for_other_languages_only(tmp_path):
    typescript_only = _detail(tmp_path / "one", {"a.ts": ""})
    with_java = _detail(tmp_path / "two", {"a.ts": "", "b.java": ""})
    assert typescript_only["warnings"] == []
    assert with_java["warnings"] == [_GENERIC]


def test_build_map_passes_the_accelerator_on(tmp_path):
    _write(tmp_path, {"a.ts": 'import "./b";', "b.ts": ""})
    result = build_map(tmp_path, "HEAD", max_tokens=10_000_000, plain_dir=True, ts_accelerator=_FAKE)
    assert result["summary"]["edge_counts"] == {"resolved": 1}


# --- The command line -------------------------------------------------------------


def _cli(root, out, *flags):
    args = [sys.executable, str(_SCRIPT), str(root), "--plain-dir", "--out", str(out), *flags]
    subprocess.run(args, check=True, capture_output=True, timeout=60)
    return json.loads(out.read_text(encoding="utf-8"))


def test_no_accelerators_flag_forces_the_floor(tmp_path):
    _write(tmp_path / "repo", {"a.ts": 'import "./b";', "b.ts": ""})
    written = _cli(tmp_path / "repo", tmp_path / "map.json", "--no-accelerators")
    assert set(written["tool_versions"]) == {"python", "git"}
    assert written["detail"]["import_edges"] == []
    assert written["detail"]["warnings"] == [
        "typescript imports not extracted (tree-sitter accelerator disabled by --no-accelerators)"
    ]


@requires_tree_sitter
def test_accelerated_map_differs_only_in_typescript_edges(tmp_path):
    _write(tmp_path / "repo", {"a.ts": 'import "./b";', "b.ts": "", "c.py": "import os\n"})
    fast = _cli(tmp_path / "repo", tmp_path / "fast.json")
    floor = _cli(tmp_path / "repo", tmp_path / "floor.json", "--no-accelerators")

    assert [edge["to_path"] for edge in _typescript(fast["detail"])] == ["b.ts"]
    assert set(fast["tool_versions"]) - set(floor["tool_versions"]) == {"tree_sitter", "tree_sitter_typescript"}

    fast["detail"]["import_edges"] = [e for e in fast["detail"]["import_edges"] if e["lang"] != "typescript"]
    fast["detail"]["warnings"] = floor["detail"]["warnings"]
    fast["summary"]["edge_counts"] = floor["summary"]["edge_counts"]
    fast["tool_versions"] = floor["tool_versions"]
    fast["generated_at"] = floor["generated_at"]
    assert fast == floor


@requires_tree_sitter
def test_versions_are_recorded_only_when_the_accelerator_ran(tmp_path):
    _write(tmp_path / "repo", {"a.py": ""})
    assert set(_cli(tmp_path / "repo", tmp_path / "map.json")["tool_versions"]) == {"python", "git"}


@requires_tree_sitter
def test_two_scans_give_the_same_edges(tmp_path):
    _write(tmp_path / "repo", {f"{name}.ts": 'import "./b"; import "./a"; import "zod";' for name in "abcd"})
    first = _cli(tmp_path / "repo", tmp_path / "1.json")
    second = _cli(tmp_path / "repo", tmp_path / "2.json")
    assert first["detail"] == second["detail"]


# --- Review findings, 2026-12-17 -------------------------------------------------


@pytest.mark.parametrize(
    ("imports", "count"),
    [
        ('"@acme/core"', "1 naming a package of this repository, 0 using a path or build-tool alias"),
        ('"@/lib/x"', "0 naming a package of this repository, 1 using a path or build-tool alias"),
    ],
)
def test_one_kind_alone_still_gives_the_warning(tmp_path, imports, count):
    files = {"core/package.json": '{"name": "@acme/core"}', "a.ts": f"import {imports};"}
    assert _detail(tmp_path, files)["warnings"] == [f"typescript imports left unresolved: {count}"]


def test_only_files_named_package_json_are_read(tmp_path):
    files = {"notpackage.json": '{"imports": {"#x": "./b.ts"}}', "a.ts": 'import "#x";', "b.ts": ""}
    assert [edge["to_path"] for edge in _typescript(_detail(tmp_path, files))] == [None]


def test_oversized_imports_field_is_named_in_a_warning(tmp_path):
    imports = ", ".join(f'"#p{i}/*": "./x/*"' for i in range(101))
    files = {"ui/package.json": f'{{"imports": {{{imports}}}}}', "ui/a.ts": 'import "#p1/y";'}
    assert (
        "ui/package.json: imports field too large to follow; its # imports are left unresolved"
        in (_detail(tmp_path, files)["warnings"])
    )


def test_uppercase_tsx_extension_uses_the_tsx_grammar(tmp_path):
    seen = {}

    def extract(source, is_tsx):
        seen[source] = is_tsx
        return Extraction([], 0, False)

    _detail(tmp_path, {"A.TSX": "1", "B.Ts": "2"}, TsAccelerator({}, extract))
    assert seen == {b"1": True, b"2": False}


@pytest.mark.parametrize("name", ["a.mts", "b.cts"])
def test_module_typescript_files_are_stated_as_not_read(tmp_path, name):
    """L3: .mts and .cts are not parsed in phase A, so say so."""
    warnings = _detail(tmp_path, {name: 'import "./x";'})["warnings"]
    assert "imports in .mts and .cts files not extracted" in warnings


def test_broken_install_does_not_stop_a_scan(tmp_path):
    """M1, end to end: a tree-sitter folder without metadata, as an interrupted
    uninstall leaves it."""
    (tmp_path / "site" / "tree_sitter-0.27.0.dist-info").mkdir(parents=True)
    _write(tmp_path / "repo", {"a.py": "import os\n"})
    args = [sys.executable, str(_SCRIPT), str(tmp_path / "repo"), "--plain-dir", "--out", str(tmp_path / "m.json")]
    env = {**os.environ, "PYTHONPATH": str(tmp_path / "site")}
    assert subprocess.run(args, capture_output=True, timeout=60, env=env).returncode == 0


# --- Third review, 2026-12-17 ------------------------------------------------------


def test_package_json_files_are_not_all_held_in_memory_at_once(tmp_path):
    """H1: identical copies cost nothing in git, so a small clone could hold
    gigabytes of parsed manifests at the same moment."""
    import tracemalloc

    body = '{"x": [' + ", ".join(["{}"] * 100_000) + "]}"
    _write(tmp_path, {"a.ts": 'import "./b";', **{f"p{i}/package.json": body for i in range(8)}})
    files = ["a.ts", *(f"p{i}/package.json" for i in range(8))]
    tracemalloc.start()
    scan_typescript(tmp_path, files[:2], _FAKE, "")
    one = tracemalloc.get_traced_memory()[1]
    tracemalloc.reset_peak()
    scan_typescript(tmp_path, files, _FAKE, "")
    eight = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert eight < 2 * one


def test_edges_are_sorted_whatever_the_file_order(tmp_path):
    _write(tmp_path, {"b.ts": 'import "./a";', "a.ts": 'import "./b";'})
    edges, _, _ = scan_typescript(tmp_path, ["b.ts", "a.ts"], _FAKE, "")
    assert [edge["from_path"] for edge in edges] == ["a.ts", "b.ts"]


def test_parser_never_sees_more_than_the_read_limit(tmp_path, monkeypatch):
    seen = []

    def extract(source, is_tsx):
        seen.append(len(source))
        return Extraction([], 0, False)

    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_READ_BYTES", 10)
    _write(tmp_path, {"a.ts": "x" * 50})
    scan_typescript(tmp_path, ["a.ts"], TsAccelerator({}, extract), "")
    assert seen == [10]


@pytest.mark.parametrize(
    ("specifier", "expected"),
    [
        ("bun:test", ("external", "high")),
        ("cloudflare:workers", ("external", "high")),
        ("deno:x", ("external", "high")),
        ("npm:zod", ("third_party", "high")),
        ("npm:zod@^3.0.0", ("third_party", "high")),
        ("npm:@scope/pkg@1", ("unresolved", "high")),
        ("jsr:@std/path", ("unresolved", "high")),
        ("virtual:icons", ("unresolved", "low")),
    ],
)
def test_runtime_and_registry_prefixes_are_not_build_tool_aliases(tmp_path, specifier, expected):
    """L4: only virtual: and astro: name modules a build tool makes up."""
    files = {"package.json": '{"dependencies": {"zod": "3"}}', "a.ts": f'import "{specifier}";'}
    detail = _detail(tmp_path, files)
    assert [(edge["resolution"], edge["confidence"]) for edge in _typescript(detail)] == [expected]
    aliases = 1 if specifier.startswith("virtual:") else 0
    counted = [warning for warning in detail["warnings"] if "build-tool alias" in warning]
    expected = "typescript imports left unresolved: 0 naming a package of this repository, 1 using"
    assert [warning.startswith(expected) for warning in counted] == [True] * aliases


@pytest.mark.parametrize("key", ["summary", "declared", "oversized", "imports"])
def test_package_json_cannot_pass_itself_off_as_a_summary(tmp_path, key):
    """A scanned file is not trusted to say it is already reduced. A key that
    once marked a summary let one line of JSON stop the scan."""
    files = {"package.json": f'{{"{key}": true, "name": "x"}}', "a.ts": 'import "./b";', "b.ts": ""}
    assert [edge["to_path"] for edge in _typescript(_detail(tmp_path, files))] == ["b.ts"]


def test_edges_past_the_per_file_limit_are_left_out_and_counted(tmp_path):
    source = 'import "./b";\n' * MAX_EDGES_PER_FILE + 'import "./c";\n' * 2
    detail = _detail(tmp_path, {"a.ts": source, "b.ts": "", "c.ts": ""})
    assert [edge["raw_specifier"] for edge in _typescript(detail)] == ["./b"] * MAX_EDGES_PER_FILE
    assert f"a.ts: 2 imports left out, over the limit of {MAX_EDGES_PER_FILE} per file" in detail["warnings"]


def test_counts_in_collapsed_warnings_are_added_up(tmp_path):
    files = {f"f{index:02}.ts": 'import "https://a";\nimport "https://b";\n' for index in range(24)}
    detail = _detail(tmp_path, files)
    left_out = "typescript import(s) left out because the specifier is not a plain path or name"
    assert detail["warnings"] == [
        f"21 more files: 42 {left_out}",
        f"f00.ts: 2 {left_out}",
        f"f01.ts: 2 {left_out}",
        f"f02.ts: 2 {left_out}",
    ]


def test_files_skipped_after_parser_failures_are_collapsed_too(tmp_path):
    def extract(source, is_tsx):
        raise ExtractionFailed("skipped after 3 failures of the typescript parser")

    detail = _detail(tmp_path, {f"f{index:02}.ts": "" for index in range(30)}, TsAccelerator({}, extract))
    message = "skipped after 3 failures of the typescript parser, imports not extracted"
    assert detail["warnings"] == [f"27 more files: {message}", *(f"f0{index}.ts: {message}" for index in range(3))]


# --- Exported names (schema 1.3) --------------------------------------------------


def _fake_extract_exports(source, is_tsx):
    """Also records ``export const NAME`` by regex, and counts ``export =``."""
    text = source.decode("utf-8")
    found = _fake_extract(source, is_tsx)
    names = tuple(re.findall(r"export const (\S+)", text))
    return found._replace(exports=names, exports_left_out=text.count("export ="))


_EXPORTS = TsAccelerator(_FAKE.versions, _fake_extract_exports)


def test_exported_names_of_all_files_become_one_sorted_unique_list(tmp_path):
    files = {"b.ts": "export const Zed\nexport const alpha", "a.ts": "export const Zed", "c.py": "", "d.ts": ""}
    detail = _detail(tmp_path, files, _EXPORTS)
    assert detail["exports"] == ["Zed", "alpha"]
    assert detail["warnings"] == []


def test_without_the_accelerator_no_names_are_recorded_and_no_new_warning_appears(tmp_path):
    detail = _detail(tmp_path, {"a.ts": "export const x"}, None, "not installed")
    assert detail["exports"] == []
    assert detail["warnings"] == ["typescript imports not extracted (tree-sitter accelerator not installed)"]


def test_exports_that_cannot_be_named_are_counted_per_file(tmp_path):
    detail = _detail(tmp_path, {"a.ts": "export = x\nexport const ok"}, _EXPORTS)
    assert detail["exports"] == ["ok"]
    assert detail["warnings"] == [
        "a.ts: 1 typescript export(s) without a recorded name "
        "(destructuring, export =, export import, or not a plain identifier)"
    ]


def test_names_past_the_per_file_limit_are_left_out_and_counted(tmp_path):
    source = "".join(f"export const n{index:04}\n" for index in range(MAX_EXPORTS_PER_FILE + 2))
    detail = _detail(tmp_path, {"a.ts": source}, _EXPORTS)
    assert len(detail["exports"]) == MAX_EXPORTS_PER_FILE
    assert f"n{MAX_EXPORTS_PER_FILE + 1:04}" not in detail["exports"]
    expected = f"a.ts: 2 typescript exported name(s) left out, over the limit of {MAX_EXPORTS_PER_FILE} per file"
    assert detail["warnings"] == [expected]


def test_a_name_exported_twice_by_a_file_uses_one_place_of_the_per_file_limit(tmp_path):
    """The signatures of an overloaded function each export the same name."""
    overloads = "export const overloaded\n" * 3
    others = "".join(f"export const p{index:04}\n" for index in range(MAX_EXPORTS_PER_FILE - 1))
    detail = _detail(tmp_path, {"a.ts": overloads + others}, _EXPORTS)
    assert len(detail["exports"]) == MAX_EXPORTS_PER_FILE
    assert detail["warnings"] == []


def test_names_past_the_per_scan_limit_are_left_out_and_counted(tmp_path):
    per_file = MAX_EXPORTS_PER_FILE
    files_needed = MAX_EXPORTS_PER_SCAN // per_file + 1
    files = {
        f"f{number}.ts": "".join(f"export const f{number}n{index:04}\n" for index in range(per_file))
        for number in range(files_needed)
    }
    detail = _detail(tmp_path, files, _EXPORTS)
    left_out = files_needed * per_file - MAX_EXPORTS_PER_SCAN
    assert len(detail["exports"]) == MAX_EXPORTS_PER_SCAN
    assert detail["exports"] == sorted(detail["exports"])
    expected = f"{left_out} typescript exported name(s) left out, over the limit of {MAX_EXPORTS_PER_SCAN} per scan"
    assert detail["warnings"] == [expected]


def test_names_past_the_per_scan_character_limit_are_left_out_and_counted(tmp_path):
    """A name may be 200 characters, so a count alone does not bound the map."""
    length, per_file, file_count = 150, 300, 3
    files = {
        f"f{number}.ts": "".join(
            f"export const f{number}n{index:03}{'x' * (length - 6)}\n" for index in range(per_file)
        )
        for number in range(file_count)
    }
    detail = _detail(tmp_path, files, _EXPORTS)
    kept = MAX_EXPORT_CHARACTERS_PER_SCAN // length
    every_name = sorted(re.findall(r"export const (\S+)", "".join(files.values())))
    assert {len(name) for name in every_name} == {length}
    assert detail["exports"] == every_name[:kept]
    expected = (
        f"{len(every_name) - kept} typescript exported name(s) left out, "
        f"over the limit of {MAX_EXPORT_CHARACTERS_PER_SCAN} characters per scan"
    )
    assert detail["warnings"] == [expected]


@pytest.mark.parametrize("letter", ["\u4e00", "\U00020000"], ids=["basic plane", "astral plane"])
def test_the_character_limit_counts_names_as_the_map_writes_them(tmp_path, letter):
    """The map is ASCII JSON, so one such letter is written as 6 or 12 characters."""
    files = {
        f"f{number}.ts": "".join(f"export const {letter * 100}{number}n{index:03}\n" for index in range(500))
        for number in range(2)
    }
    detail = _detail(tmp_path, files, _EXPORTS)
    written = sum(len(json.dumps(name)) - 2 for name in detail["exports"])
    longest = len(json.dumps(letter * 100)) - 2 + len("0n000")
    assert MAX_EXPORT_CHARACTERS_PER_SCAN - longest < written <= MAX_EXPORT_CHARACTERS_PER_SCAN
    assert estimate_tokens(detail["exports"]) <= 30_000  # the bound repo-map-schema.md states
    left_out = 1000 - len(detail["exports"])
    expected = (
        f"{left_out} typescript exported name(s) left out, "
        f"over the limit of {MAX_EXPORT_CHARACTERS_PER_SCAN} characters per scan"
    )
    assert detail["warnings"] == [expected]


def test_exported_names_are_never_pruned(tmp_path):
    _write(tmp_path, {"a.ts": "export const kept"})
    built = build_map(tmp_path, "HEAD", plain_dir=True, max_tokens=1, ts_accelerator=_EXPORTS)
    assert built["truncation_applied"] is True
    assert built["detail"]["exports"] == ["kept"]


def test_cli_writes_schema_1_3_with_exported_names(tmp_path):
    _write(tmp_path / "repo", {"a.ts": ""})
    written = _cli(tmp_path / "repo", tmp_path / "map.json", "--no-accelerators")
    assert written["schema_version"] == "1.4"
    assert written["detail"]["exports"] == []


@requires_tree_sitter
def test_real_parser_records_exported_names_in_a_scan(tmp_path):
    _write(tmp_path / "repo", {"a.ts": "export class GenericParser {}\nfunction hidden() {}\n"})
    written = _cli(tmp_path / "repo", tmp_path / "map.json")
    assert written["detail"]["exports"] == ["GenericParser"]


# --- tsconfig path aliases (R15) ----------------------------------------------------


def test_alias_import_becomes_a_low_confidence_edge(tmp_path):
    config = '{\n  // comment\n  "compilerOptions": {"paths": {"@/*": ["./src/*"],}},\n}'
    detail = _detail(tmp_path, {"ui/tsconfig.json": config, "ui/src/a.ts": 'import "@/b";', "ui/src/b.ts": ""})
    [edge] = _typescript(detail)
    assert (edge["raw_specifier"], edge["to_path"]) == ("@/b", "ui/src/b.ts")
    assert (edge["resolution"], edge["confidence"]) == ("resolved", "low")
    assert detail["warnings"] == []


def test_alias_that_leads_nowhere_is_still_counted(tmp_path):
    config = '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}'
    detail = _detail(tmp_path, {"tsconfig.json": config, "src/a.ts": 'import "@/gone";'})
    assert detail["warnings"] == [
        "typescript imports left unresolved: 0 naming a package of this repository, 1 using a path or build-tool alias"
    ]


def test_unscanned_base_config_is_named_only_when_an_alias_stayed_unresolved(tmp_path):
    config = '{"extends": "@tsconfig/node20"}'
    message = "tsconfig.json: extends a config that was not followed, so path aliases may be missing"
    used = _detail(tmp_path / "used", {"tsconfig.json": config, "a.ts": 'import "@/b"; import "@/c";'})
    unused = _detail(tmp_path / "unused", {"tsconfig.json": config, "a.ts": 'import "./b";', "b.ts": ""})
    assert used["warnings"].count(message) == 1
    assert unused["warnings"] == []


def test_unreadable_tsconfig_is_stated_and_does_not_end_the_scan(tmp_path):
    detail = _detail(tmp_path, {"tsconfig.json": "{", "a.ts": 'import "./b";', "b.ts": ""})
    assert detail["warnings"] == ["tsconfig.json: could not be read, path aliases in it not resolved"]
    assert len(_typescript(detail)) == 1


def test_without_the_accelerator_no_tsconfig_is_read(tmp_path):
    detail = _detail(tmp_path, {"tsconfig.json": "{", "a.ts": ""}, None, "not installed")
    assert detail["warnings"] == ["typescript imports not extracted (tree-sitter accelerator not installed)"]


# --- JavaScript ---------------------------------------------------------------


def _javascript(detail):
    return [edge for edge in detail["import_edges"] if edge["lang"] == "javascript"]


@pytest.mark.parametrize("name", ["a.js", "a.jsx", "a.mjs", "a.cjs"])
def test_javascript_import_becomes_a_complete_edge(tmp_path, name):
    detail = _detail(tmp_path, {f"src/{name}": 'import "./b";', "src/b.js": ""})
    assert detail["import_edges"] == [
        {
            "from_path": f"src/{name}",
            "to_path": "src/b.js",
            "raw_specifier": "./b",
            "lang": "javascript",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]
    assert detail["warnings"] == []


def test_each_language_resolves_by_its_own_order(tmp_path):
    files = {"a.js": 'import "./c.js";', "b.ts": 'import "./c.js";', "c.js": "", "c.ts": ""}
    edges = _detail(tmp_path, files)["import_edges"]
    assert [(edge["from_path"], edge["to_path"]) for edge in edges] == [("a.js", "c.js"), ("b.ts", "c.ts")]


@pytest.mark.parametrize(
    ("files", "languages"),
    [({"a.js": ""}, "javascript"), ({"a.js": "", "b.ts": ""}, "typescript and javascript")],
)
def test_without_the_accelerator_the_warning_names_each_language(tmp_path, files, languages):
    detail = _detail(tmp_path, files, None, "not installed")
    assert detail["import_edges"] == []
    assert detail["warnings"] == [f"{languages} imports not extracted (tree-sitter accelerator not installed)"]


def test_typescript_is_parsed_first_and_javascript_as_jsx(tmp_path):
    """A bundle that uses up the limits of the parser must not cost TypeScript edges."""
    seen = []

    def extract(source, is_tsx):
        seen.append((source, is_tsx))
        return Extraction([], 0, False)

    _write(tmp_path, {"a.js": "1", "b.ts": "2", "c.mjs": "3", "d.tsx": "4"})
    scan_typescript(tmp_path, ["a.js", "b.ts", "c.mjs", "d.tsx"], TsAccelerator({}, extract), "")
    assert seen == [(b"2", False), (b"4", True), (b"1", True), (b"3", True)]


def test_warnings_about_a_javascript_file_name_its_language(tmp_path):
    files = {
        "lib/package.json": '{"name": "lib", "main": "./gone.js"}',
        "a.js": 'import "lib"; import "https://x.example"; SYNTAX ERROR',
    }
    assert _detail(tmp_path, files)["warnings"] == [
        "a.js: 1 javascript import(s) left out because the specifier is not a plain path or name",
        "a.js: javascript parse errors, imports after the first one were left out",
        "javascript imports left unresolved: 1 naming a package of this repository, 0 using a path or build-tool alias",
    ]


@requires_tree_sitter
def test_real_parser_reads_commonjs_and_jsx(tmp_path):
    accelerator, _reason = detect_ts_accelerator()
    files = {
        "a.js": '#!/usr/bin/env node\nconst b = require("./b");\nmodule.exports = { b };\n',
        "b.js": 'import c from "./c";\nexport const View = () => <c.D x={1}>hi</c.D>;\n',
        "c.jsx": 'export default function Page() { return <></>; }\nimport("./a.js");\n',
    }
    detail = _detail(tmp_path, files, accelerator)
    assert [(edge["from_path"], edge["to_path"]) for edge in _javascript(detail)] == [
        ("a.js", "b.js"),
        ("b.js", "c.jsx"),
        ("c.jsx", "a.js"),
    ]
    assert detail["exports"] == ["Page", "View"]
    assert detail["warnings"] == []


@requires_tree_sitter
def test_parser_versions_are_recorded_for_a_javascript_repository(tmp_path):
    _write(tmp_path / "repo", {"a.js": 'require("./b");', "b.js": ""})
    written = _cli(tmp_path / "repo", tmp_path / "map.json")
    assert set(written["tool_versions"]) == {"python", "git", "tree_sitter", "tree_sitter_typescript"}
    assert [edge["to_path"] for edge in written["detail"]["import_edges"]] == ["b.js"]


# --- Declared dependency names, 2026-12-22 -------------------------------------------


def _manifest(names):
    return json.dumps({"dependencies": dict.fromkeys(names, "1")})


def _resolutions(detail):
    return {edge["raw_specifier"]: edge["resolution"] for edge in _typescript(detail)}


def test_package_json_with_more_dependency_names_than_the_limit_is_not_used(tmp_path):
    files = {"package.json": _manifest(f"d{i}" for i in range(5001)), "a.ts": 'import "d0";'}
    detail = _detail(tmp_path, files)
    assert _resolutions(detail) == {"d0": "unresolved"}
    assert "package.json: more than 5000 dependency names, not used to resolve imports" in detail["warnings"]


def test_package_json_with_exactly_the_limit_of_dependency_names_is_used(tmp_path):
    files = {"package.json": _manifest(f"d{i}" for i in range(5000)), "a.ts": 'import "d0";'}
    detail = _detail(tmp_path, files)
    assert _resolutions(detail) == {"d0": "third_party"}
    assert detail["warnings"] == []


def test_over_long_dependency_name_does_not_count_toward_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_DECLARED_NAMES_PER_MANIFEST", 1)
    files = {"package.json": _manifest(["x" * 215, "zod"]), "a.ts": 'import "zod";'}
    detail = _detail(tmp_path, files)
    assert _resolutions(detail) == {"zod": "third_party"}
    assert not any("dependency names, not used" in warning for warning in detail["warnings"])


def test_manifests_past_the_dependency_names_of_a_scan_are_not_used(tmp_path, monkeypatch):
    """Identical copies cost nothing in git, so the whole scan has a limit too.
    A later manifest that still fits is kept."""
    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_DECLARED_NAMES_PER_SCAN", 3)
    files = {
        "p0/package.json": _manifest(["a", "b"]),
        "p1/package.json": _manifest(["c", "d"]),
        "p2/package.json": _manifest(["e", "f"]),
        "p3/package.json": _manifest(["g"]),
        "x.ts": 'import "a"; import "c"; import "e"; import "g";',
    }
    detail = _detail(tmp_path, files)
    assert _resolutions(detail) == {"a": "third_party", "c": "unresolved", "e": "unresolved", "g": "third_party"}
    assert detail["warnings"] == [
        "2 package.json file(s) not used to resolve imports, over the limit of 3 dependency names per scan"
    ]


def test_manifest_over_its_own_limit_does_not_use_up_the_limit_of_the_scan(tmp_path, monkeypatch):
    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_DECLARED_NAMES_PER_MANIFEST", 2)
    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_DECLARED_NAMES_PER_SCAN", 2)
    files = {"p0/package.json": _manifest(["a", "b", "c"]), "p1/package.json": _manifest(["d", "e"])}
    detail = _detail(tmp_path, {**files, "x.ts": 'import "a"; import "d";'})
    assert _resolutions(detail) == {"a": "unresolved", "d": "third_party"}
    assert detail["warnings"] == ["p0/package.json: more than 2 dependency names, not used to resolve imports"]


def test_package_json_not_used_for_its_names_is_treated_as_unreadable(tmp_path, monkeypatch):
    """The same path as a manifest over the read limit: its name and # imports
    are not followed either."""
    monkeypatch.setattr("repomapper.scan.imports_ts.MAX_DECLARED_NAMES_PER_MANIFEST", 1)
    manifest = json.dumps({"dependencies": {"a": "1", "b": "1"}, "imports": {"#x": "./x.ts"}})
    detail = _detail(tmp_path, {"package.json": manifest, "a.ts": 'import "#x";', "x.ts": ""})
    assert [(edge["to_path"], edge["confidence"]) for edge in _typescript(detail)] == [(None, "low")]
