"""Python source from a scanned repository is untrusted, and the parser is
recursive. Measured on 2026-12-17: a 100,000-long chain such as ``a+a+...``
overflowed the C stack of Python 3.9 (the process died), and raised an uncaught
RecursionError on 3.12 and 3.14. Prefix chains such as ``not not ...`` raised
MemoryError on both."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from repomapper.scan import imports_py
from repomapper.scan.imports_py import build_module_map, extract_edges

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_repo_map.py"
_CHAINS = {
    "binop": lambda n: "x = " + "a+" * n + "a\n",
    "attribute": lambda n: "x = a" + ".b" * n + "\n",
    "call": lambda n: "x = f" + "()" * n + "\n",
    "subscript": lambda n: "x = a" + "[0]" * n + "\n",
    "unary": lambda n: "x = " + "-" * n + "1\n",
    "not": lambda n: "x = " + "not " * n + "a\n",
    "lambda": lambda n: "x = " + "lambda: " * n + "1\n",
    "ternary": lambda n: "x = " + "a if b else " * n + "a\n",
    "power": lambda n: "x = " + "2**" * n + "2\n",
}
_TOO_DEEP = "{}: expression nested too deeply to parse safely, imports not extracted"


def _edges(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    names = sorted(files)
    return extract_edges(tmp_path, names, build_module_map(names))


def test_hostile_files_cost_only_themselves_in_a_whole_scan(tmp_path):
    """In a child process: on Python 3.9 a regression kills the interpreter."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for kind, make in _CHAINS.items():
        (repo / f"{kind}.py").write_text(make(200_000), encoding="utf-8")
    (repo / "good.py").write_text("import os\n", encoding="utf-8")
    out = tmp_path / "map.json"
    args = [sys.executable, str(_SCRIPT), str(repo), "--plain-dir", "--out", str(out)]
    result = subprocess.run(args, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr[-500:]
    detail = json.loads(out.read_text(encoding="utf-8"))["detail"]
    assert [(edge["from_path"], edge["raw_specifier"]) for edge in detail["import_edges"]] == [("good.py", "os")]
    assert sorted(detail["warnings"]) == sorted(_TOO_DEEP.format(f"{kind}.py") for kind in _CHAINS)


@pytest.mark.parametrize("kind", sorted(_CHAINS))
def test_chain_over_the_limit_is_refused_before_parsing(tmp_path, kind, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("the parser must not see this file")

    monkeypatch.setattr(imports_py, "_parse_python", never)
    source = _CHAINS[kind](imports_py.MAX_CHAIN_LENGTH + 1)
    assert _edges(tmp_path, {"deep.py": source}) == ([], [_TOO_DEEP.format("deep.py")])


@pytest.mark.parametrize("kind", sorted(_CHAINS))
def test_chain_at_the_limit_is_parsed_and_walked(tmp_path, kind):
    """The tree is then about as deep as the chain, so walking it recursively
    would overflow Python's recursion limit."""
    source = "def f():\n    import os\n    " + _CHAINS[kind](imports_py.MAX_CHAIN_LENGTH)
    edges, warnings = _edges(tmp_path, {"ok.py": source})
    assert warnings == []
    assert [edge["raw_specifier"] for edge in edges] == ["os"]


@pytest.mark.parametrize(
    "source",
    [
        "TABLE = [" + ", ".join(f"-{i}" for i in range(50_000)) + "]\nimport os\n",
        "TABLE = {" + ", ".join(f"{i}: (a.b, f(x)[0])" for i in range(20_000)) + "}\nimport os\n",
        "x = (" + " and ".join("a" for _ in range(5_000)) + ")\nimport os\n",
        "x = " + " ".join('"s"' for _ in range(50_000)) + "\nimport os\n",
        "x = '" + "+." * 50_000 + "'  # " + "-" * 5_000 + "\nimport os\n",
        "x = [\n" + "".join(f"    a.b.c({i}),\n" for i in range(20_000)) + "]\nimport os\n",
    ],
    ids=["long list", "long dict", "long and", "implicit concatenation", "operators in text", "many lines"],
)
def test_large_but_flat_code_is_still_read(tmp_path, source):
    edges, warnings = _edges(tmp_path, {"data.py": source})
    assert warnings == []
    assert [edge["raw_specifier"] for edge in edges] == ["os"]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RecursionError("deep"), "x.py: could not be parsed, imports not extracted"),
        (MemoryError(), "x.py: could not be parsed, imports not extracted"),
        (
            ValueError("source code string cannot contain null bytes"),
            "x.py: could not be parsed, imports not extracted",
        ),
        (SyntaxError("bad"), "x.py: syntax error, imports not extracted"),
    ],
)
def test_every_parser_failure_becomes_a_warning(tmp_path, monkeypatch, error, expected):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(imports_py, "_parse_python", fail)
    assert _edges(tmp_path, {"x.py": "import os\n"}) == ([], [expected])


def test_null_byte_after_the_binary_sniff_does_not_stop_a_scan(tmp_path):
    """is_binary only samples the start of a file."""
    (tmp_path / "x.py").write_bytes(b"import os\n" + b"#" * 20_000 + b"\n\x00\n")
    (tmp_path / "y.py").write_text("import sys\n", encoding="utf-8")
    edges, warnings = extract_edges(tmp_path, ["x.py", "y.py"], build_module_map(["x.py", "y.py"]))
    assert [edge["from_path"] for edge in edges] == ["y.py"]
    assert len(warnings) == 1
    assert warnings[0].startswith("x.py: ")


def test_file_the_tokenizer_rejects_is_a_syntax_error(tmp_path):
    edges, warnings = _edges(tmp_path, {"x.py": "import os\nx = (\n"})
    assert (edges, warnings) == ([], ["x.py: syntax error, imports not extracted"])
