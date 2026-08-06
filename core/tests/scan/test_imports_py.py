from repomapper.scan.imports_py import build_module_map, extract_edges


def test_module_map():
    files = ["pkg/__init__.py", "pkg/a.py", "pkg/sub/__init__.py", "pkg/sub/b.py"]
    mm = build_module_map(files)
    assert mm["pkg.a"] == "pkg/a.py"
    assert mm["pkg.sub"] == "pkg/sub/__init__.py"
    assert mm["pkg.sub.b"] == "pkg/sub/b.py"
    assert mm["pkg"] == "pkg/__init__.py"


def test_module_map_top_level_module():
    files = ["standalone.py"]
    mm = build_module_map(files)
    assert mm["standalone"] == "standalone.py"


def test_module_map_ignores_non_python_files():
    files = ["pkg/__init__.py", "pkg/a.py", "README.md", "pkg/data.json"]
    mm = build_module_map(files)
    assert set(mm) == {"pkg", "pkg.a"}


def test_module_map_deterministic_output():
    files = ["pkg/__init__.py", "pkg/a.py", "pkg/sub/__init__.py", "pkg/sub/b.py"]
    first = build_module_map(files)
    second = build_module_map(list(reversed(files)))
    assert first == second


# --- Dual keying: the real importable name, alongside the full-path name ----
#
# A repo with an import root below the scan root (src/ layout, or this repo's
# own core/) writes "import repomapper.scan.inventory", never
# "import core.repomapper.scan.inventory". The map keys BOTH forms so the
# scanner can resolve its own imports and the oracle accepts the name a guide
# would actually cite. See build_module_map's docstring.


def test_module_map_keys_both_full_path_and_real_importable_name():
    files = [
        "core/repomapper/__init__.py",
        "core/repomapper/scan/__init__.py",
        "core/repomapper/scan/inventory.py",
    ]
    mm = build_module_map(files)
    # Every pre-existing full-path-derived key is still present, unchanged.
    assert mm["core.repomapper.scan.inventory"] == "core/repomapper/scan/inventory.py"
    assert mm["core.repomapper.scan"] == "core/repomapper/scan/__init__.py"
    assert mm["core.repomapper"] == "core/repomapper/__init__.py"
    # ...and the name actually written in an import statement resolves too.
    assert mm["repomapper.scan.inventory"] == "core/repomapper/scan/inventory.py"
    assert mm["repomapper.scan"] == "core/repomapper/scan/__init__.py"
    assert mm["repomapper"] == "core/repomapper/__init__.py"


def test_module_map_top_level_package_adds_no_stripped_keys():
    # "pkg" is already at the scan root: nothing to strip, so the map is
    # exactly what it was before dual keying.
    files = ["pkg/__init__.py", "pkg/a.py"]
    mm = build_module_map(files)
    assert set(mm) == {"pkg", "pkg.a"}


def test_module_map_namespace_package_gets_no_stripped_key():
    # No __init__.py anywhere on the path: there is no principled place to
    # stop stripping, so only the full-path key is registered.
    files = ["a/b/c.py"]
    mm = build_module_map(files)
    assert set(mm) == {"a.b.c"}


def test_module_map_stripped_key_skipped_when_two_files_collide_on_it():
    files = ["src/pkg/__init__.py", "lib/pkg/__init__.py"]
    mm = build_module_map(files)
    assert set(mm) == {"src.pkg", "lib.pkg"}
    assert "pkg" not in mm


def test_module_map_stripped_key_skipped_when_it_collides_with_a_full_key():
    # "src/pkg/mod.py" would strip to "pkg.mod", but a different file is
    # already keyed there by its own full path -- so the stripped key is not
    # added and "pkg.mod" keeps pointing at the file it literally names.
    files = ["pkg/__init__.py", "pkg/mod.py", "src/pkg/__init__.py", "src/pkg/mod.py"]
    mm = build_module_map(files)
    assert mm["pkg.mod"] == "pkg/mod.py"
    assert mm["pkg"] == "pkg/__init__.py"
    assert mm["src.pkg.mod"] == "src/pkg/mod.py"


def test_module_map_stripped_keys_deterministic_under_shuffled_input():
    files = [
        "core/repomapper/__init__.py",
        "core/repomapper/scan/__init__.py",
        "core/repomapper/scan/inventory.py",
        "src/pkg/__init__.py",
        "lib/pkg/__init__.py",
        "a/b/c.py",
    ]
    first = build_module_map(files)
    for rotation in range(1, len(files)):
        shuffled = files[rotation:] + files[:rotation]
        assert build_module_map(shuffled) == first
    assert build_module_map(list(reversed(files))) == first


def test_import_of_real_module_name_resolves_under_src_layout(tmp_path):
    # End-to-end: the specifier a file in this layout actually writes
    # ("import mypkg.b", not "import core2.mypkg.b") now resolves to a real
    # scanned path instead of being reported unresolved.
    (tmp_path / "core2" / "mypkg").mkdir(parents=True)
    (tmp_path / "core2" / "mypkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "core2" / "mypkg" / "a.py").write_text("import mypkg.b\n", encoding="utf-8")
    (tmp_path / "core2" / "mypkg" / "b.py").write_text("X = 1\n", encoding="utf-8")
    files = [
        "core2/mypkg/__init__.py",
        "core2/mypkg/a.py",
        "core2/mypkg/b.py",
    ]
    edges, _warnings = extract_edges(tmp_path, files, build_module_map(files))

    matches = [e for e in edges if e["raw_specifier"] == "mypkg.b"]
    assert len(matches) == 1
    assert matches[0]["resolution"] == "resolved"
    assert matches[0]["to_path"] == "core2/mypkg/b.py"
    assert matches[0]["from_path"] == "core2/mypkg/a.py"
