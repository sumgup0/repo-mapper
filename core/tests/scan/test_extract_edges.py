"""Tests for ``extract_edges``: real files on disk, parsed by the real function.

Per the task brief, these deliberately do not hand-build module maps in
isolation -- each test writes real ``.py`` files under ``tmp_path``, builds the
module map from the real file listing, and calls the real ``ast``-based
extractor, so a bug in either module_map construction or ast resolution would
be caught end-to-end.
"""

from repomapper.scan.fsutil import MAX_EDGES_PER_FILE
from repomapper.scan.imports_py import build_module_map, extract_edges


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _edges_for(root, files):
    module_map = build_module_map(files)
    edges, warnings = extract_edges(root, files, module_map)
    return edges, [str(w) for w in warnings]


def test_absolute_import_resolves(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "")
    _write(tmp_path, "user.py", "import pkg.a\n")
    files = ["pkg/__init__.py", "pkg/a.py", "user.py"]
    edges, warnings = _edges_for(tmp_path, files)
    user_edges = [e for e in edges if e["from_path"] == "user.py"]
    assert user_edges == [
        {
            "from_path": "user.py",
            "to_path": "pkg/a.py",
            "raw_specifier": "pkg.a",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]
    assert warnings == []


def test_relative_bare_from_import_resolves_sibling_submodule(tmp_path):
    # `from . import b` inside pkg/a.py: pkg.a's own package is "pkg",
    # level=1 -> base package "pkg"; "b" resolves as the submodule pkg.b.
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "from . import b\n")
    _write(tmp_path, "pkg/b.py", "")
    files = ["pkg/__init__.py", "pkg/a.py", "pkg/b.py"]
    edges, warnings = _edges_for(tmp_path, files)
    a_edges = [e for e in edges if e["from_path"] == "pkg/a.py"]
    assert a_edges == [
        {
            "from_path": "pkg/a.py",
            "to_path": "pkg/b.py",
            "raw_specifier": ".b",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]
    assert warnings == []


def test_relative_from_module_import_resolves_sibling_module(tmp_path):
    # `from .sibling import x` inside pkg/a.py -> base "pkg.sibling"; "x" is
    # not itself a submodule of pkg.sibling, so this falls back to
    # pkg/sibling.py (the package/attribute interpretation), low confidence.
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "from .sibling import x\n")
    _write(tmp_path, "pkg/sibling.py", "x = 1\n")
    files = ["pkg/__init__.py", "pkg/a.py", "pkg/sibling.py"]
    edges, warnings = _edges_for(tmp_path, files)
    a_edges = [e for e in edges if e["from_path"] == "pkg/a.py"]
    assert a_edges == [
        {
            "from_path": "pkg/a.py",
            "to_path": "pkg/sibling.py",
            "raw_specifier": ".sibling.x",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "low",
        }
    ]
    assert warnings == []


def test_relative_import_missing_target_is_unresolved(tmp_path):
    # `from . import b`, but pkg/b.py does not exist AND pkg/__init__.py is
    # not even in the scanned file set (so there is no fallback target of
    # any kind to point at) -- must not guess a target.
    _write(tmp_path, "pkg/a.py", "from . import b\n")
    files = ["pkg/a.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    a_edges = [e for e in edges if e["from_path"] == "pkg/a.py"]
    assert a_edges == [
        {
            "from_path": "pkg/a.py",
            "to_path": None,
            "raw_specifier": ".b",
            "lang": "python",
            "resolution": "unresolved",
            "confidence": "low",
        }
    ]


def test_relative_import_falls_back_to_package_init_when_submodule_absent(tmp_path):
    # `from . import b`: pkg/b.py does not exist, but pkg/__init__.py does --
    # `b` might be a name defined inside pkg/__init__.py itself (the
    # package/attribute interpretation), which is a legitimate, valid Python
    # import; the edge target falls back to pkg's own file, marked low
    # confidence since it is not statically confirmed that `b` is defined
    # there.
    _write(tmp_path, "pkg/__init__.py", "b = 1\n")
    _write(tmp_path, "pkg/a.py", "from . import b\n")
    files = ["pkg/__init__.py", "pkg/a.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    a_edges = [e for e in edges if e["from_path"] == "pkg/a.py"]
    assert a_edges == [
        {
            "from_path": "pkg/a.py",
            "to_path": "pkg/__init__.py",
            "raw_specifier": ".b",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "low",
        }
    ]


def test_relative_import_climbs_two_packages(tmp_path):
    # `from ..other import y` inside pkg/sub/c.py: pkg.sub.c's own package is
    # "pkg.sub" (level=1 base); level=2 climbs one further to "pkg". Full
    # base becomes "pkg.other".
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/other.py", "y = 1\n")
    _write(tmp_path, "pkg/sub/__init__.py", "")
    _write(tmp_path, "pkg/sub/c.py", "from ..other import y\n")
    files = ["pkg/__init__.py", "pkg/other.py", "pkg/sub/__init__.py", "pkg/sub/c.py"]
    edges, warnings = _edges_for(tmp_path, files)
    c_edges = [e for e in edges if e["from_path"] == "pkg/sub/c.py"]
    assert c_edges == [
        {
            "from_path": "pkg/sub/c.py",
            "to_path": "pkg/other.py",
            "raw_specifier": "..other.y",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "low",
        }
    ]
    assert warnings == []


def test_relative_import_climbing_past_root_is_unresolved(tmp_path):
    # `from ... import z` (level=3) from a top-level module has nowhere left
    # to climb to -- must not wrap around or guess; unresolved.
    _write(tmp_path, "top.py", "from ... import z\n")
    files = ["top.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    assert edges == [
        {
            "from_path": "top.py",
            "to_path": None,
            "raw_specifier": "...z",
            "lang": "python",
            "resolution": "unresolved",
            "confidence": "low",
        }
    ]


def test_stdlib_import_is_external(tmp_path):
    _write(tmp_path, "user.py", "import os\nimport sys\n")
    files = ["user.py"]
    edges, warnings = _edges_for(tmp_path, files)
    assert edges == [
        {
            "from_path": "user.py",
            "to_path": None,
            "raw_specifier": "os",
            "lang": "python",
            "resolution": "external",
            "confidence": "high",
        },
        {
            "from_path": "user.py",
            "to_path": None,
            "raw_specifier": "sys",
            "lang": "python",
            "resolution": "external",
            "confidence": "high",
        },
    ]
    assert warnings == []


def test_stdlib_fallback_set_covers_common_post_review_additions(tmp_path):
    # Regression for the post-M3-review expansion of _STDLIB_FALLBACK: these
    # names were flagged as missing (common stdlib modules that would have
    # under-drawn to "unresolved" on Python <3.10, where sys.stdlib_module_names
    # doesn't exist). Exercised through the real extract_edges pipeline, not
    # the raw set, so this catches drift regardless of which classification
    # path (sys.stdlib_module_names vs _STDLIB_FALLBACK) is active on the
    # interpreter running the tests.
    names = ["asyncio", "concurrent", "email", "gzip", "zipfile", "signal", "tarfile"]
    _write(tmp_path, "user.py", "".join(f"import {n}\n" for n in names))
    files = ["user.py"]
    edges, warnings = _edges_for(tmp_path, files)
    assert warnings == []
    assert [e["raw_specifier"] for e in edges] == sorted(names)
    assert all(e["resolution"] == "external" and e["confidence"] == "high" for e in edges)


def test_nonexistent_import_is_unresolved(tmp_path):
    _write(tmp_path, "user.py", "import totally_nonexistent_thing\n")
    files = ["user.py"]
    edges, warnings = _edges_for(tmp_path, files)
    assert edges == [
        {
            "from_path": "user.py",
            "to_path": None,
            "raw_specifier": "totally_nonexistent_thing",
            "lang": "python",
            "resolution": "unresolved",
            "confidence": "high",
        }
    ]
    assert warnings == []


def test_syntax_error_file_skipped_not_crashed(tmp_path):
    _write(tmp_path, "broken.py", "def f(:\n    pass\n")
    _write(tmp_path, "fine.py", "import os\n")
    files = ["broken.py", "fine.py"]
    edges, warnings = _edges_for(tmp_path, files)
    # broken.py contributes no edges, but the whole run still proceeds.
    assert all(e["from_path"] != "broken.py" for e in edges)
    assert any(e["from_path"] == "fine.py" for e in edges)
    assert any("broken.py" in w and "syntax error" in w for w in warnings)


def test_aliased_import_resolves_with_raw_written_specifier(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "")
    _write(tmp_path, "user.py", "import pkg.a as pa\n")
    files = ["pkg/__init__.py", "pkg/a.py", "user.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    user_edges = [e for e in edges if e["from_path"] == "user.py"]
    assert user_edges == [
        {
            "from_path": "user.py",
            "to_path": "pkg/a.py",
            "raw_specifier": "pkg.a",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]


def test_aliased_from_import_resolves_with_raw_written_specifier(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "")
    _write(tmp_path, "user.py", "from pkg import a as pa\n")
    files = ["pkg/__init__.py", "pkg/a.py", "user.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    user_edges = [e for e in edges if e["from_path"] == "user.py"]
    assert user_edges == [
        {
            "from_path": "user.py",
            "to_path": "pkg/a.py",
            "raw_specifier": "pkg.a",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]


def test_multiple_imports_in_one_statement_become_separate_edges(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/a.py", "")
    _write(tmp_path, "user.py", "import os, pkg.a\n")
    files = ["pkg/__init__.py", "pkg/a.py", "user.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    user_edges = [e for e in edges if e["from_path"] == "user.py"]
    # Sorted by (from_path, raw_specifier): "os" < "pkg.a" alphabetically.
    assert user_edges == [
        {
            "from_path": "user.py",
            "to_path": None,
            "raw_specifier": "os",
            "lang": "python",
            "resolution": "external",
            "confidence": "high",
        },
        {
            "from_path": "user.py",
            "to_path": "pkg/a.py",
            "raw_specifier": "pkg.a",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        },
    ]


def test_import_submodule_that_is_not_actually_a_module_is_unresolved(tmp_path):
    # `import pkg.a` where pkg.a is NOT a real submodule (only pkg itself
    # exists) is invalid Python at runtime unless pkg.a genuinely resolves;
    # falling back to a "pkg" edge here would assert a wrong-but-plausible
    # dependency, which is exactly what must never happen. Must be
    # unresolved, not silently rewritten to point at pkg's own file.
    _write(tmp_path, "pkg/__init__.py", "a = 1\n")
    _write(tmp_path, "user.py", "import pkg.a\n")
    files = ["pkg/__init__.py", "user.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    assert edges == [
        {
            "from_path": "user.py",
            "to_path": None,
            "raw_specifier": "pkg.a",
            "lang": "python",
            "resolution": "unresolved",
            "confidence": "high",
        }
    ]


def test_import_bare_package_resolves_to_init(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "user.py", "import pkg\n")
    files = ["pkg/__init__.py", "user.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    assert edges == [
        {
            "from_path": "user.py",
            "to_path": "pkg/__init__.py",
            "raw_specifier": "pkg",
            "lang": "python",
            "resolution": "resolved",
            "confidence": "high",
        }
    ]


def test_edges_sorted_by_from_path_then_raw_specifier(tmp_path):
    _write(tmp_path, "b_user.py", "import os\n")
    _write(tmp_path, "a_user.py", "import sys\nimport os\n")
    files = ["a_user.py", "b_user.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    keys = [(e["from_path"], e["raw_specifier"]) for e in edges]
    assert keys == sorted(keys)


def test_binary_file_skipped_without_crash(tmp_path):
    binary_path = tmp_path / "weird.py"
    binary_path.write_bytes(b"\x00\x01\x02import os\n")
    files = ["weird.py"]
    edges, _warnings = _edges_for(tmp_path, files)
    assert edges == []


def test_utf8_bom_file_is_parsed_and_its_imports_kept(tmp_path):
    # Windows editors save with a UTF-8 byte order mark. Python itself runs
    # such a file; ast.parse on a str that still starts with U+FEFF does not.
    (tmp_path / "bom.py").write_bytes(b"\xef\xbb\xbfimport os\n")
    edges, warnings = _edges_for(tmp_path, ["bom.py"])
    assert [(e["from_path"], e["raw_specifier"], e["resolution"]) for e in edges] == [("bom.py", "os", "external")]
    assert warnings == []


def test_edges_past_the_per_file_limit_are_left_out_and_counted(tmp_path):
    # The limit counts edges, not statements: the last statement straddles it.
    limit = MAX_EDGES_PER_FILE
    _write(tmp_path, "many.py", "import a\n" * (limit - 1) + "from m import b, c, d\n")
    _write(tmp_path, "few.py", "import os\n")
    edges, warnings = _edges_for(tmp_path, ["few.py", "many.py"])
    kept = [e["raw_specifier"] for e in edges if e["from_path"] == "many.py"]
    assert kept == ["a"] * (limit - 1) + ["m.b"]
    assert [e["raw_specifier"] for e in edges if e["from_path"] == "few.py"] == ["os"]
    assert warnings == [f"many.py: 2 imports left out, over the limit of {limit} per file"]


def test_a_file_at_the_per_file_limit_loses_nothing(tmp_path):
    _write(tmp_path, "full.py", "import a\n" * MAX_EDGES_PER_FILE)
    edges, warnings = _edges_for(tmp_path, ["full.py"])
    assert len(edges) == MAX_EDGES_PER_FILE
    assert warnings == []


def _root_package_files(tmp_path, a_source, with_root_init):
    _write(tmp_path, "a.py", a_source)
    _write(tmp_path, "sib.py", "x = 1\n")
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/mod.py", "")
    files = ["a.py", "pkg/__init__.py", "pkg/mod.py", "sib.py"]
    if with_root_init:
        _write(tmp_path, "__init__.py", "")
        files.insert(0, "__init__.py")
    return files


def _targets_by_specifier(edges, from_path="a.py"):
    return {
        e["raw_specifier"]: (e["to_path"], e["resolution"], e["confidence"])
        for e in edges
        if e["from_path"] == from_path
    }


def test_root_relative_from_module_import_resolves_like_its_absolute_form_when_the_root_is_a_package(tmp_path):
    files = _root_package_files(tmp_path, "from .sib import x\nfrom sib import x\n", with_root_init=True)
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0])
    assert targets[".sib.x"] == targets["sib.x"]
    assert targets[".sib.x"][:2] == ("sib.py", "resolved")


def test_root_relative_bare_from_import_resolves_like_import_of_the_module_when_the_root_is_a_package(tmp_path):
    files = _root_package_files(tmp_path, "from . import sib\nimport sib\n", with_root_init=True)
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0])
    assert targets[".sib"] == targets["sib"] == ("sib.py", "resolved", "high")


def test_root_relative_import_of_a_subpackage_module_resolves_like_its_absolute_form(tmp_path):
    files = _root_package_files(tmp_path, "from .pkg import mod\nfrom pkg import mod\n", with_root_init=True)
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0])
    assert targets[".pkg.mod"] == targets["pkg.mod"]
    assert targets[".pkg.mod"] == ("pkg/mod.py", "resolved", "high")


def test_root_relative_import_of_a_missing_module_stays_unresolved_when_the_root_is_a_package(tmp_path):
    files = _root_package_files(tmp_path, "from .missing import x\nfrom .json import y\n", with_root_init=True)
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0])
    assert targets == {".missing.x": (None, "unresolved", "low"), ".json.y": (None, "unresolved", "low")}


def test_root_relative_imports_stay_unresolved_when_the_root_holds_no_init(tmp_path):
    source = "from .sib import x\nfrom . import sib\nfrom .pkg import mod\nfrom .missing import x\n"
    files = _root_package_files(tmp_path, source, with_root_init=False)
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0])
    assert targets == {
        ".sib.x": (None, "unresolved", "low"),
        ".sib": (None, "unresolved", "low"),
        ".pkg.mod": (None, "unresolved", "low"),
        ".missing.x": (None, "unresolved", "low"),
    }


def test_root_relative_import_climbing_above_a_package_root_stays_unresolved(tmp_path):
    files = _root_package_files(tmp_path, "from .. import sib\n", with_root_init=True)
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0])
    assert targets == {"..sib": (None, "unresolved", "low")}


def test_level_two_import_from_one_level_below_a_package_root_is_unchanged(tmp_path):
    files = _root_package_files(tmp_path, "", with_root_init=True)
    _write(tmp_path, "pkg/mod.py", "from ... import sib\nfrom .. import sib\n")
    targets = _targets_by_specifier(_edges_for(tmp_path, files)[0], from_path="pkg/mod.py")
    assert targets["...sib"] == (None, "unresolved", "low")
    # Level 2 from pkg/mod.py lands on the empty root package, as it did before.
    assert targets["..sib"] == (None, "unresolved", "low")
