from __future__ import annotations

import pytest
from repomapper.scan.edges import EdgeTarget
from repomapper.scan.go_resolve import GoContext, build_go_context, governing_module, resolve_go_import
from repomapper.scan.gomod import GoMod

_ROOT = GoMod("example.com/m", ("github.com/x/y",))
_FROM = "cmd/app/main.go"
_DEFAULT_FILES = ["go.mod", _FROM]


def _context(files: list[str], modules: dict[str, GoMod | None]) -> GoContext:
    return build_go_context([*_DEFAULT_FILES, *files], modules)


def _resolve(
    specifier: str, files: list[str] | None = None, modules: dict[str, GoMod | None] | None = None
) -> EdgeTarget:
    context = _context(files or [], {"": _ROOT} if modules is None else modules)
    return resolve_go_import(_FROM, specifier, context)


_AE7_FILES = ["sub/go.mod", "sub/a.go", "internal/store/store.go"]
_AE7_MODULES: dict[str, GoMod | None] = {"": _ROOT, "sub": None}


def test_an_import_of_a_package_of_this_module_resolves_to_its_directory():
    context = _context(["cmd/app/main.go", "internal/store/store.go"], {"": _ROOT})
    target = resolve_go_import("cmd/app/main.go", "example.com/m/internal/store", context)
    assert target == EdgeTarget("internal/store", "resolved", "high", "own")


def test_a_directory_holding_only_test_files_is_not_a_package_so_the_import_is_own_missing():
    target = _resolve("example.com/m/internal/store", ["internal/store/store_test.go"])
    assert target == EdgeTarget(None, "unresolved", "high", "own-missing")


def test_an_import_of_the_root_package_resolves_to_dot():
    target = _resolve("example.com/m", ["doc.go"])
    assert target == EdgeTarget(".", "resolved", "high", "own")


def test_the_cgo_pseudo_package_is_external():
    assert _resolve("C") == EdgeTarget(None, "external", "high", "cgo")


def test_a_standard_library_package_is_external():
    assert _resolve("net/http") == EdgeTarget(None, "external", "high", "stdlib")


def test_a_path_below_a_declared_dependency_is_third_party():
    assert _resolve("github.com/x/y/sub") == EdgeTarget(None, "third_party", "high", "declared")


def test_a_longer_name_that_merely_starts_with_a_declared_dependency_is_not_a_path_below_it():
    assert _resolve("github.com/x/yz") == EdgeTarget(None, "unresolved", "high", "none")


def test_a_path_declared_nowhere_is_unresolved():
    assert _resolve("github.com/other/z") == EdgeTarget(None, "unresolved", "high", "none")


def test_a_package_of_a_nested_module_of_this_repository_is_another_module():
    target = _resolve(
        "example.com/m/tools/gen",
        ["tools/go.mod", "tools/gen/g.go"],
        {"": _ROOT, "tools": GoMod("example.com/m/tools", ())},
    )
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")


def test_a_nested_module_also_required_by_the_root_is_still_another_module():
    root = GoMod("example.com/m", ("example.com/m/tools", "github.com/x/y"))
    target = _resolve(
        "example.com/m/tools/gen",
        ["tools/go.mod", "tools/gen/g.go"],
        {"": root, "tools": GoMod("example.com/m/tools", ())},
    )
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")


def test_a_sibling_module_whose_path_has_no_dot_is_another_module():
    target = _resolve("tools", ["tools/go.mod", "tools/g.go"], {"": _ROOT, "tools": GoMod("tools", ())})
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")


def test_a_path_declared_by_two_scanned_modules_is_another_module():
    dup = GoMod("example.com/dup", ())
    target = _resolve("example.com/dup/x", ["a/go.mod", "b/go.mod"], {"": _ROOT, "a": dup, "b": dup})
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")


def test_an_unusable_go_mod_ends_the_search_for_the_governing_module():
    context = _context(_AE7_FILES, _AE7_MODULES)
    target = resolve_go_import("sub/a.go", "example.com/m/internal/store", context)
    assert target == EdgeTarget(None, "unresolved", "high", "none")


def test_a_file_under_an_unusable_go_mod_still_knows_the_standard_library():
    context = _context(_AE7_FILES, _AE7_MODULES)
    assert resolve_go_import("sub/a.go", "fmt", context) == EdgeTarget(None, "external", "high", "stdlib")


def test_a_module_named_like_the_standard_library_is_shadowed():
    context = _context(["a.go", "sub/x.go"], {"": GoMod("log", ())})
    assert resolve_go_import("a.go", "log/sub", context) == EdgeTarget(None, "unresolved", "low", "shadowed")


def test_a_file_with_no_go_mod_above_it_resolves_nothing_in_any_module():
    target = _resolve("example.com/m/internal/store", ["internal/store/store.go"], {})
    assert target == EdgeTarget(None, "unresolved", "high", "none")


def test_a_relative_import_path_is_unresolved():
    assert _resolve("./store") == EdgeTarget(None, "unresolved", "high", "none")


@pytest.mark.parametrize(
    "specifier",
    [
        "example.com/m/cmd/../internal/store",
        "example.com/m/./internal/store",
        "example.com/m//internal/store",
        "example.com/m/",
    ],
)
def test_a_dot_dot_dot_or_empty_element_below_the_module_path_never_resolves(specifier: str):
    assert _resolve(specifier, ["internal/store/store.go"]) == EdgeTarget(None, "unresolved", "high", "none")


def test_an_import_path_whose_case_differs_from_the_directory_does_not_resolve():
    target = _resolve("example.com/m/Internal/Store", ["internal/store/store.go"])
    assert target == EdgeTarget(None, "unresolved", "high", "own-missing")


def test_a_module_below_the_scan_root_resolves_to_a_posix_directory_several_levels_deep():
    context = _context(
        ["svc/go.mod", "svc/a.go", "svc/pkg/deep/d.go"],
        {"": _ROOT, "svc": GoMod("example.com/svc", ())},
    )
    target = resolve_go_import("svc/a.go", "example.com/svc/pkg/deep", context)
    assert target == EdgeTarget("svc/pkg/deep", "resolved", "high", "own")
    assert target.to_path is not None
    assert "\\" not in target.to_path


def test_governing_module_is_the_nearest_scanned_go_mod_at_or_above_the_file():
    assert governing_module(_FROM, _context([], {"": _ROOT})) == ("", "example.com/m")
    assert governing_module("sub/a.go", _context(_AE7_FILES, _AE7_MODULES)) == ("sub", None)
    assert governing_module(_FROM, _context([], {})) is None


@pytest.mark.parametrize(
    "specifier",
    ["github.com/x/y/", "github.com/x/y/../../z", "net/../x", "net//http", "/net/http", "./store", "../store", "."],
)
def test_an_import_path_with_an_empty_dot_or_dot_dot_element_is_unresolved_before_any_other_rule(specifier: str):
    assert _resolve(specifier) == EdgeTarget(None, "unresolved", "high", "none")


def test_a_go_mod_in_the_target_directory_itself_makes_it_another_module():
    target = _resolve("example.com/m/tools", ["tools/t.go"], {"": _ROOT, "tools": GoMod("example.com/m/tools", ())})
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")


def test_an_unusable_nested_go_mod_still_ends_the_own_module():
    target = _resolve("example.com/m/sub/pkg", ["sub/pkg/p.go"], {"": _ROOT, "sub": None})
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")


def test_a_file_of_a_nested_module_importing_the_root_module_sees_another_module():
    context = _context(["svc/a.go", "internal/store/store.go"], {"": _ROOT, "svc": GoMod("example.com/svc", ())})
    target = resolve_go_import("svc/a.go", "example.com/m/internal/store", context)
    assert target == EdgeTarget(None, "unresolved", "low", "other-module")
