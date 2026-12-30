"""Python source from a scanned repository is untrusted, and the parser is
recursive. Measured on 2026-12-17: a 100,000-long chain such as ``a+a+...``
raised RecursionError on 3.12 and 3.14 that nothing caught, and prefix chains
such as ``not not ...`` raised MemoryError. (On 3.9 they killed the process,
which is why 3.12 is now the floor.)"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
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
    # Found by a security review of an earlier fix, a token check that these
    # slipped past.
    "subscript with commas": lambda n: "x = a" + "[0,0]" * n + "\n",
    "call with commas": lambda n: "x = f" + "(a,b)" * n + "\n",
    "f-string": lambda n: 'x = f"{' + "a+" * n + 'a}"\n',
    "elif": lambda n: "if a:\n    pass\n" + "elif a:\n    pass\n" * n,
}
_FAILED = "{}: could not be parsed, imports not extracted"


def _edges(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    names = sorted(files)
    edges, warnings = extract_edges(tmp_path, names, build_module_map(names))
    return edges, [str(w) for w in warnings]


def test_hostile_files_cost_only_themselves_in_a_whole_scan(tmp_path):
    """In a child process, so that a regression cannot take pytest down too."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for kind, make in _CHAINS.items():
        (repo / f"{kind}.py").write_text(make(100_000), encoding="utf-8")
    (repo / "good.py").write_text("import os\n", encoding="utf-8")
    out = tmp_path / "map.json"
    args = [sys.executable, str(_SCRIPT), str(repo), "--plain-dir", "--out", str(out)]
    result = subprocess.run(args, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr[-500:]
    detail = json.loads(out.read_text(encoding="utf-8"))["detail"]
    assert [(edge["from_path"], edge["raw_specifier"]) for edge in detail["import_edges"]] == [("good.py", "os")]
    # How deep a tree parses depends on the stack the platform gives Python:
    # on Linux, 3.14 parsed most of these (CI, 2026-12-17), on Windows none.
    # Either way a file is parsed or named, never the end of the scan.
    assert set(detail["warnings"]) <= {_FAILED.format(f"{kind}.py") for kind in _CHAINS}


@pytest.mark.parametrize("kind", sorted(_CHAINS))
def test_deep_tree_that_does_parse_is_walked_without_recursion(tmp_path, kind):
    """2,000 levels parse on every supported Python (measured 2026-12-17 on
    3.12, 3.13 and 3.14), and a recursive walk needs at least a frame a level,
    past the default recursion limit of 1,000."""
    source = "def f():\n    import os\n" + textwrap.indent(_CHAINS[kind](2000), "    ")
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
    assert str(warnings[0]).startswith("x.py: ")


def test_file_the_tokenizer_rejects_is_a_syntax_error(tmp_path):
    edges, warnings = _edges(tmp_path, {"x.py": "import os\nx = (\n"})
    assert (edges, warnings) == ([], ["x.py: syntax error, imports not extracted"])


# --- Specifiers that may not enter the map, 2026-12-22 -------------------------------

_LEFT_OUT = "{}: {} python import(s) left out because the specifier is not a plain path or name"


def _tree(tmp_path, files):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    names = sorted(files)
    edges, warnings = extract_edges(tmp_path, names, build_module_map(names))
    return edges, [str(w) for w in warnings]


def test_import_from_a_module_name_too_long_for_a_specifier_is_left_out_and_counted(tmp_path):
    edges, warnings = _edges(tmp_path, {"x.py": f"from {'m' * 5000} import a, b\n"})
    assert (edges, warnings) == ([], [_LEFT_OUT.format("x.py", 2)])


@pytest.mark.parametrize(
    "source",
    [
        f"import {'m' * 201}\nimport os\n",
        f"from os import {'n' * 201}\nimport os\n",
        "import os\nfrom . import " + "n" * 200,
    ],
    ids=["module", "imported name", "relative"],
)
def test_ordinary_import_beside_an_over_long_one_is_kept(tmp_path, source):
    edges, warnings = _edges(tmp_path, {"x.py": source})
    assert [edge["raw_specifier"] for edge in edges] == ["os"]
    assert warnings == [_LEFT_OUT.format("x.py", 1)]


def test_specifier_of_exactly_200_characters_is_kept(tmp_path):
    edges, warnings = _edges(tmp_path, {"x.py": f"from {'m' * 100} import {'n' * 99}\n"})
    assert [len(edge["raw_specifier"]) for edge in edges] == [200]
    assert warnings == []


def test_relative_imports_still_give_the_edges_they_gave_before(tmp_path):
    files = {
        "top/__init__.py": "",
        "top/pkg/__init__.py": "",
        "top/pkg/mod.py": "",
        "top/sub/__init__.py": "",
        "top/sub/sib.py": "",
        "top/sub/a.py": "from . import sib\nfrom ..pkg import mod\n",
    }
    edges, warnings = _tree(tmp_path, files)
    assert warnings == []
    assert edges == [
        {
            "from_path": "top/sub/a.py",
            "to_path": "top/pkg/mod.py",
            "raw_specifier": "..pkg.mod",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        },
        {
            "from_path": "top/sub/a.py",
            "to_path": "top/sub/sib.py",
            "raw_specifier": ".sib",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        },
    ]


def test_specifier_holding_an_invisible_letter_is_left_out_and_counted(tmp_path):
    edges, warnings = _edges(tmp_path, {"x.py": "import a\u3164b\nimport os\n"})
    assert [edge["raw_specifier"] for edge in edges] == ["os"]
    assert warnings == [_LEFT_OUT.format("x.py", 1)]


def test_many_names_from_one_huge_module_name_do_not_take_memory(tmp_path):
    """Before the length check each name built a specifier as long as the module
    name: 5000 names from a 2 MB one would hold about 10 GB."""
    import tracemalloc

    names = ", ".join(["a"] * 5000)
    module = "m" * (imports_py.MAX_READ_BYTES - len(names) - 100)
    (tmp_path / "x.py").write_text(f"from {module} import {names}\n", encoding="utf-8")
    tracemalloc.start()
    try:
        edges, warnings = extract_edges(tmp_path, ["x.py"], build_module_map(["x.py"]))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert (edges, [str(w) for w in warnings]) == ([], [_LEFT_OUT.format("x.py", 5000)])
    assert peak < 50 * 1024 * 1024
