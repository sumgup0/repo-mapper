"""Path aliases read from scanned ``tsconfig.json`` files (R15)."""

from __future__ import annotations

import json

import pytest
from repomapper.scan import tsconfig
from repomapper.scan.ts_resolve import AliasTable
from repomapper.scan.tsconfig import load_alias_tables, parse_jsonc


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"@/*": ["./src/*"], "b": "*/"}', {"@/*": ["./src/*"], "b": "*/"}),
        ('{"a": 1, // note "x"\n "b": 2}', {"a": 1, "b": 2}),
        ('{/* one\n two */ "a": 1}', {"a": 1}),
        ('{"a": [1, 2, ], }', {"a": [1, 2]}),
        ('{"a": 1, /* last */ }', {"a": 1}),
        ('{"a": ",]", "b": "// no", "c": "\\"/*"}', {"a": ",]", "b": "// no", "c": '"/*'}),
        ('\ufeff{"a": 1}', {"a": 1}),
    ],
    ids=[
        "star in string",
        "line comment",
        "block comment",
        "trailing commas",
        "comma then comment",
        "strings kept",
        "bom",
    ],
)
def test_comments_and_trailing_commas_are_removed_outside_strings_only(text, expected):
    assert parse_jsonc(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "{", '{"a": 1 /* open', '{"a": "open', "[" * 100_000, '{"a": 1,,}'],
    ids=["empty", "open object", "open comment", "open string", "deep nesting", "two commas"],
)
def test_anything_else_malformed_is_a_value_error(text):
    with pytest.raises(ValueError):
        parse_jsonc(text)


@pytest.mark.parametrize("pattern", [tsconfig._COMMENT_RE, tsconfig._TRAILING_COMMA_RE], ids=["comment", "comma"])
@pytest.mark.parametrize(
    "tail", ["", "x", "\\", '\\"', "\\\\"], ids=["nothing", "text", "backslash", "escaped quote", "two"]
)
def test_an_unclosed_string_is_matched_to_the_end(pattern, tail):
    """If it were not, the search would start over at every quote inside it: 256 KB
    took minutes when the string ended in a lone backslash (2026-12-21)."""
    text = '"' + '\\"' * 3 + tail
    assert pattern.match(text).end() == len(text)


# --- One table per tsconfig.json ---------------------------------------------------

_EMPTY = AliasTable({}, (), "", None, False)
_AT = (("@/", "", ("./src/*",)),)  # what "@/*": ["./src/*"] becomes


def _load(tmp_path, files):
    for path, content in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    tables, warnings = load_alias_tables(tmp_path, list(files))
    return tables, [str(w) for w in warnings]


def _config(extends=None, **options):
    config = {"compilerOptions": options}
    return config if extends is None else {"extends": extends, **config}


def _unread(path):
    return f"{path}: could not be read, path aliases in it not resolved"


def _over_limit(path):
    return f"{path}: too many or too long path aliases to follow, none of them resolved"


def _bad_chain(path):
    return f"{path}: extends itself or too many configs, path aliases not resolved"


def test_a_config_gives_its_directory_a_table(tmp_path):
    files = {"ui/tsconfig.json": _config(paths={"@/*": ["./src/*"]}), "ui/tsconfig.build.json": _config(paths={})}
    assert _load(tmp_path, files) == ({"ui": AliasTable({}, _AT, "ui", None, False)}, [])


def test_a_config_without_aliases_still_has_a_table(tmp_path):
    """The nearest config governs a file, so an empty one must be seen."""
    files = {"tsconfig.json": _config(paths={"@/*": ["./src/*"]}), "ui/tsconfig.json": _config(strict=True)}
    assert _load(tmp_path, files) == ({"": AliasTable({}, _AT, "", None, False), "ui": _EMPTY}, [])


@pytest.mark.parametrize("extends", ["../base.json", "../base", ["../base.json"]], ids=["file", "no .json", "list"])
def test_inherited_rules_stay_relative_to_the_config_that_declares_them(tmp_path, extends):
    files = {"base.json": _config(paths={"~/*": ["./lib/*"]}), "ui/tsconfig.json": _config(extends)}
    assert _load(tmp_path, files) == ({"ui": AliasTable({}, (("~/", "", ("./lib/*",)),), "", None, False)}, [])


def test_own_paths_replace_the_inherited_ones_even_when_empty(tmp_path):
    files = {"base.json": _config(paths={"~/*": ["./lib/*"]}), "ui/tsconfig.json": _config("../base.json", paths={})}
    assert _load(tmp_path, files) == ({"ui": _EMPTY}, [])


def test_the_last_of_several_extends_wins(tmp_path):
    files = {
        "a.json": _config(paths={"a": ["./a"]}, baseUrl="./one"),
        "b.json": _config(paths={"b": ["./b"]}),
        "ui/tsconfig.json": _config(["../a.json", "../b.json"]),
    }
    tables, _warnings = _load(tmp_path, files)
    assert tables["ui"] == AliasTable({"b": ("./b",)}, (), "one", "one", False)


def test_base_url_is_inherited_apart_from_paths(tmp_path):
    files = {"base.json": _config(baseUrl="./src"), "ui/tsconfig.json": _config("../base", paths={"@/*": ["x/*"]})}
    assert _load(tmp_path, files) == ({"ui": AliasTable({}, (("@/", "", ("x/*",)),), "src", "src", False)}, [])


@pytest.mark.parametrize(
    "target", ["src/*", "${configDir}/src/*", "/src/*"], ids=["not relative", "configDir", "absolute"]
)
def test_a_target_that_cannot_be_followed_takes_its_whole_rule_with_it(tmp_path, target):
    """It may be where the import leads, so a later target proves nothing. The
    first kind needs a ``baseUrl``; TypeScript refuses it too."""
    paths = {"@/*": [target, "./lib/*"], "x": ["./x"]}
    tables, _warnings = _load(tmp_path, {"tsconfig.json": _config(paths=paths)})
    assert tables[""] == AliasTable({"x": ("./x",)}, (("@/", "", ()),), "", None, False)


def test_patterns_are_ordered_as_typescript_tries_them(tmp_path):
    """Longest text before the star first, and the first declared on a tie."""
    paths = {"*": ["./t/*"], "@/*": ["./1/*"], "@app": ["./app"], "@/ui/*": ["./2/*"], "@/*.css": ["./3/*"]}
    tables, _warnings = _load(tmp_path, {"tsconfig.json": _config(paths=paths)})
    assert list(tables[""].exact) == ["@app"]
    assert [(before, after) for before, after, _targets in tables[""].patterns] == [
        ("@/ui/", ""), ("@/", ""), ("@/", ".css"), ("", ""),
    ]  # fmt: skip


def test_rules_that_cannot_be_followed_are_ignored_and_the_rest_kept(tmp_path):
    paths = {"*/*": ["./x/*"], "a": "./a", "b": [3, None, "", "./b"], "@/*": ["./src/*"]}
    tables, warnings = _load(tmp_path, {"tsconfig.json": _config(paths=paths)})
    assert tables[""] == AliasTable({"b": ("./b",)}, _AT, "", None, False)
    assert warnings == []


@pytest.mark.parametrize("value", [None, [], 3])
def test_paths_that_are_not_rules_still_replace_the_inherited_ones(tmp_path, value):
    files = {"base.json": _config(paths={"@/*": ["./*"]}), "ui/tsconfig.json": _config("../base.json", paths=value)}
    assert _load(tmp_path, files) == ({"ui": _EMPTY}, [])


@pytest.mark.parametrize("value", [None, 3])
def test_a_base_url_that_is_not_text_unsets_the_inherited_one(tmp_path, value):
    own = _config("../base.json", baseUrl=value, paths={"@/*": ["./*"]})
    files = {
        "base.json": _config(baseUrl="."),
        "ui/tsconfig.json": own,
        "b/tsconfig.json": _config("../base.json", baseUrl=value),
    }
    rules = AliasTable({}, (("@/", "", ("./*",)),), "ui", None, False)
    assert _load(tmp_path, files) == ({"b": _EMPTY, "ui": rules}, [])


@pytest.mark.parametrize(
    "value", ["${configDir}/src", "/src", "s" * (tsconfig._MAX_TEXT + 1)], ids=["configDir", "absolute", "long"]
)
@pytest.mark.parametrize("inherited", [False, True], ids=["own", "inherited"])
def test_a_base_url_that_cannot_be_followed_leaves_no_aliases_and_is_stated(tmp_path, value, inherited):
    """Targets depend on it, so any other directory would be a guess."""
    options = {"baseUrl": value, "paths": {"@/*": ["./*"]}}
    files = {
        "base.json": _config(baseUrl=".", paths={"~/*": ["./*"]}),
        "ui/tsconfig.json": _config("../base.json", **options),
    }
    if inherited:
        files = {"base.json": _config(**options), "ui/tsconfig.json": _config("../base.json")}
    message = "ui/tsconfig.json: its baseUrl is absolute, too long or uses ${configDir}, path aliases not resolved"
    assert _load(tmp_path, files) == ({"ui": _EMPTY}, [message])


def test_own_base_url_replaces_one_that_cannot_be_followed(tmp_path):
    files = {"base.json": _config(baseUrl="${configDir}"), "ui/tsconfig.json": _config("../base.json", baseUrl="./src")}
    assert _load(tmp_path, files) == ({"ui": AliasTable({}, (), "ui/src", "ui/src", False)}, [])


@pytest.mark.parametrize("extends", [["@x/base", "../plain.json"], ["../plain.json", "@x/base"]])
def test_an_unscanned_base_counts_wherever_it_is_in_the_list(tmp_path, extends):
    tables, _warnings = _load(tmp_path, {"plain.json": _config(), "ui/tsconfig.json": _config(extends)})
    assert tables["ui"].incomplete is True


def test_an_unscanned_base_may_hold_the_rules_a_base_url_is_for(tmp_path):
    tables, _warnings = _load(tmp_path, {"tsconfig.json": _config("@acme/cfg/base.json", baseUrl="./src")})
    assert tables[""] == AliasTable({}, (), "src", "src", True)


def test_an_unscanned_base_matters_only_when_no_aliases_were_found(tmp_path):
    files = {
        "a/tsconfig.json": _config("@tsconfig/node20", paths={"@/*": ["./src/*"]}),
        "b/tsconfig.json": _config("@tsconfig/node20/tsconfig.json"),
        "c/tsconfig.json": _config("./gone.json", paths={}),
        "d/tsconfig.json": _config("../b/tsconfig.json"),
    }
    incomplete = _EMPTY._replace(incomplete=True)
    expected = {"a": AliasTable({}, _AT, "a", None, False), "b": incomplete, "c": _EMPTY, "d": incomplete}
    assert _load(tmp_path, files) == (expected, [])


def test_a_config_outside_the_scan_is_never_opened(tmp_path):
    (tmp_path / "outside.json").write_text(json.dumps(_config(paths={"@/*": ["./src/*"]})), encoding="utf-8")
    tables, warnings = _load(tmp_path / "repo", {"ui/tsconfig.json": _config("../../outside.json")})
    assert (tables, warnings) == ({"ui": _EMPTY._replace(incomplete=True)}, [])


@pytest.mark.parametrize("content", ["{", "[]", "\0", " " * (tsconfig._MAX_CONFIG_BYTES + 1)])
def test_an_unreadable_config_is_stated_and_has_no_aliases(tmp_path, content):
    assert _load(tmp_path, {"tsconfig.json": content}) == ({"": _EMPTY}, [_unread("tsconfig.json")])


def test_a_listed_config_that_is_missing_is_stated(tmp_path):
    tables, warnings = load_alias_tables(tmp_path, ["tsconfig.json"])
    assert (tables, [str(w) for w in warnings]) == ({"": _EMPTY}, [_unread("tsconfig.json")])


def test_an_unreadable_base_is_stated_once_and_own_rules_are_kept(tmp_path):
    own = _config("../base.json", paths={"@/*": ["./src/*"]})
    files = {"base.json": "{", "a/tsconfig.json": own, "b/tsconfig.json": own}
    tables, warnings = _load(tmp_path, files)
    assert tables == {name: AliasTable({}, _AT, name, None, False) for name in ("a", "b")}
    assert warnings == [_unread("base.json")]


def test_configs_that_extend_each_other_are_stated(tmp_path):
    files = {"a.json": _config("./b.json"), "b.json": _config("./a.json"), "tsconfig.json": _config("./a.json")}
    assert _load(tmp_path, files) == ({"": _EMPTY}, [_bad_chain("tsconfig.json")])


@pytest.mark.parametrize(("length", "followed"), [(20, True), (21, False), (3000, False)])
def test_a_chain_of_configs_is_followed_up_to_the_limit(tmp_path, length, followed):
    files = {f"c{index}.json": _config(f"./c{index + 1}.json") for index in range(1, length - 1)}
    files |= {"tsconfig.json": _config("./c1.json"), f"c{length - 1}.json": _config(paths={"@/*": ["./src/*"]})}
    table = AliasTable({}, _AT, "", None, False) if followed else _EMPTY
    assert _load(tmp_path, files) == ({"": table}, [] if followed else [_bad_chain("tsconfig.json")])


@pytest.mark.parametrize(
    "paths",
    [
        {f"p{index}/*": ["./x/*"] for index in range(tsconfig._MAX_PATTERNS + 1)},
        {f"p{index}": ["./x"] for index in range(tsconfig._MAX_EXACT + 1)},
        {"k" * (tsconfig._MAX_TEXT + 1): ["./x"]},
        {"k": ["./" + "x" * tsconfig._MAX_TEXT]},
        {"k": ["./x"] * (tsconfig._MAX_TARGETS + 1)},
    ],
    ids=["patterns", "exact names", "long name", "long target", "targets"],
)
def test_rules_past_a_limit_are_all_left_out_and_stated(tmp_path, paths):
    """Inherited ones do not take their place: the config did declare its own."""
    files = {"base.json": _config(paths={"@/*": ["./src/*"]}), "tsconfig.json": _config("./base.json", paths=paths)}
    assert _load(tmp_path, files) == ({"": _EMPTY}, [_over_limit("tsconfig.json")])


def test_the_whole_scan_has_a_limit_too(tmp_path, monkeypatch):
    """Identical copies of a large config cost a repository nothing in git."""
    monkeypatch.setattr(tsconfig, "_MAX_RULES_PER_SCAN", 4)  # one rule and one target each
    files = {f"{name}/tsconfig.json": _config(paths={"@/*": ["./src/*"]}) for name in "abc"}
    tables, warnings = _load(tmp_path, files)
    assert [bool(tables[name].patterns) for name in "abc"] == [True, True, False]
    assert warnings == [_over_limit("c/tsconfig.json")]


def test_configs_that_inherit_the_same_rules_share_them(tmp_path):
    """Or thousands of small configs could multiply one large one in memory."""
    files = {"base.json": _config(paths={"@/*": ["./src/*"], "x": ["./x"], "y": ["not/relative"]})}
    files |= {f"{name}/tsconfig.json": _config("../base.json") for name in "ab"}
    tables, _warnings = _load(tmp_path, files)
    assert tables["a"].patterns == _AT
    assert tables["a"].patterns is tables["b"].patterns
    assert tables["a"].exact is tables["b"].exact


# --- Output and source directories (R21) -------------------------------------------


def _directories(tmp_path, files, directory="core"):
    tables, warnings = _load(tmp_path, files)
    return tables[directory].outputs, tables[directory].source_root, warnings


@pytest.mark.parametrize(
    ("options", "outputs", "source_root"),
    [
        ({"outDir": "./dist", "rootDir": "./src"}, ("core/dist",), "core/src"),
        ({"outDir": "dist/", "rootDir": "src"}, ("core/dist",), "core/src"),
        (
            {"outDir": "./dist", "declarationDir": "./types", "rootDir": "./src"},
            ("core/types", "core/dist"),
            "core/src",
        ),
        ({"outDir": "./dist"}, ("core/dist",), None),
        ({"rootDir": "."}, (), "core"),
    ],
    ids=["both", "written otherwise", "declarations apart", "no source", "no output"],
)
def test_output_and_source_directories_are_kept(tmp_path, options, outputs, source_root):
    assert _directories(tmp_path, {"core/tsconfig.json": _config(**options)}) == (outputs, source_root, [])


def test_directories_are_inherited_from_the_config_that_declares_them(tmp_path):
    files = {"base.json": _config(outDir="./out"), "core/tsconfig.json": _config("../base.json", rootDir="./src")}
    assert _directories(tmp_path, files) == (("out",), "core/src", [])


def test_the_last_extended_config_wins_for_directories_too(tmp_path):
    files = {
        "a.json": _config(outDir="./one", rootDir="./src"),
        "b.json": _config(outDir="./two"),
        "core/tsconfig.json": _config(["../a.json", "../b.json"]),
    }
    assert _directories(tmp_path, files) == (("two",), "src", [])


@pytest.mark.parametrize("base", ["{", _config(paths={"k" * 999: ["./x"]})], ids=["unreadable", "over the limits"])
def test_a_base_read_only_for_its_directories_gives_no_warning_about_aliases(tmp_path, base):
    own = _config("../base.json", paths={"@/*": ["./src/*"]}, baseUrl=".")
    tables, warnings = _load(tmp_path, {"base.json": base, "core/tsconfig.json": own})
    assert tables["core"].patterns == _AT
    assert warnings == []


def test_a_base_read_only_for_its_directories_does_not_use_up_the_limit_of_the_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(tsconfig, "_MAX_RULES_PER_SCAN", 4)
    base = _config(paths={f"n{index}": ["./x"] for index in range(2)}, rootDir="./src")
    own = _config("./base.json", paths={"@/*": ["./src/*"]}, baseUrl=".")
    files = {
        f"{name}/{file}": config for name in "ab" for file, config in (("base.json", base), ("tsconfig.json", own))
    }
    tables, warnings = _load(tmp_path, files)
    assert [tables[name].patterns for name in "ab"] == [_AT, _AT]
    assert [tables[name].source_root for name in "ab"] == ["a/src", "b/src"]
    assert warnings == []


@pytest.mark.parametrize("value", [None, 3, "/abs", "${configDir}/x", "x" * (tsconfig._MAX_TEXT + 1)])
def test_a_directory_that_cannot_be_followed_counts_as_not_set(tmp_path, value):
    """It still replaces an inherited one, which is not the directory in use."""
    base = _config(outDir="./dist", rootDir="./src")
    files = {"base.json": base, "core/tsconfig.json": _config("../base.json", outDir=value)}
    assert _directories(tmp_path, files) == ((), "src", [])
    files["core/tsconfig.json"] = _config("../base.json", rootDir=value)
    assert _directories(tmp_path, files) == (("dist",), None, [])


def test_looking_for_directories_does_not_change_the_aliases_of_a_broken_chain(tmp_path):
    """Its own paths and baseUrl are enough, so extends was never followed. Its
    own outDir is as certain; rootDir is not found."""
    own = _config("./tsconfig.json", paths={"@/*": ["./src/*"]}, baseUrl=".", outDir="./dist")
    tables, warnings = _load(tmp_path, {"core/tsconfig.json": own})
    assert tables["core"] == AliasTable({}, _AT, "core", "core", False, ("core/dist",), None)
    assert warnings == []


def test_directories_are_kept_when_the_base_url_cannot_be_followed(tmp_path):
    config = _config(baseUrl="${configDir}", outDir="./dist", rootDir="./src")
    outputs, source_root, warnings = _directories(tmp_path, {"core/tsconfig.json": config})
    assert (outputs, source_root, len(warnings)) == (("core/dist",), "core/src", 1)
