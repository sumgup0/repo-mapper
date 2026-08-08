"""Tests for the ``third_party`` edge resolution.

An import that resolves to no file in the scanned set is not one thing: it
is either a package the repository *declares it depends on* (ordinary, and
uninteresting) or a specifier nobody can account for (worth a reader's
attention). Collapsing both into ``unresolved`` costs that field its alarm
value -- on a real 142-file scan, 127 of 161 ``unresolved`` edges were
declared dependencies, so the number read as alarming and meant nothing.

The matching rule these tests pin down is deliberately one-directional:
a declared name that matches the import's top-level segment (after PEP-503
style normalization) proves ``third_party``; a mismatch proves nothing and
stays ``unresolved``. See ``_third_party_names`` in ``imports_py`` for why
the reverse direction (import name -> distribution name, e.g. ``yaml`` ->
``PyYAML``) is not attempted.
"""

from repomapper.scan.assemble import build_detail, summarize
from repomapper.scan.imports_py import build_module_map, extract_edges


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _edges_for(root, files, manifests=None):
    module_map = build_module_map(files)
    return extract_edges(root, files, module_map, manifests=manifests)


def _pypi(*names):
    return [{"path": "pyproject.toml", "ecosystem": "pypi", "declared_dependencies": list(names)}]


def _resolution_for(edges, raw_specifier):
    return next(e["resolution"] for e in edges if e["raw_specifier"] == raw_specifier)


def test_declared_dependency_is_third_party_not_unresolved(tmp_path):
    _write(tmp_path, "app.py", "import sqlalchemy\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("sqlalchemy"))
    assert _resolution_for(edges, "sqlalchemy") == "third_party"


def test_undeclared_import_stays_unresolved(tmp_path):
    """The whole point of the split: an unaccounted-for specifier keeps the
    label that is supposed to draw attention."""
    _write(tmp_path, "app.py", "import mysterylib\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("sqlalchemy"))
    assert _resolution_for(edges, "mysterylib") == "unresolved"


def test_stdlib_still_classifies_external_even_when_also_declared(tmp_path):
    """stdlib is checked first: a repo that (oddly) declares a dependency
    shadowing a stdlib name does not turn ``import json`` into a
    third-party edge."""
    _write(tmp_path, "app.py", "import json\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("json"))
    assert _resolution_for(edges, "json") == "external"


def test_dotted_specifier_matches_on_its_top_level_segment(tmp_path):
    _write(tmp_path, "app.py", "import sqlalchemy.orm.session\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("sqlalchemy"))
    assert _resolution_for(edges, "sqlalchemy.orm.session") == "third_party"


def test_from_import_of_declared_dependency_is_third_party(tmp_path):
    _write(tmp_path, "app.py", "from fastapi import FastAPI\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("fastapi"))
    assert _resolution_for(edges, "fastapi.FastAPI") == "third_party"


def test_dash_and_underscore_forms_are_the_same_name(tmp_path):
    """PEP 503 treats ``-``/``_``/``.`` as equivalent in distribution names,
    and the import form of such a package uses ``_``."""
    _write(tmp_path, "app.py", "import typing_extensions\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("typing-extensions"))
    assert _resolution_for(edges, "typing_extensions") == "third_party"


def test_declared_name_differing_from_import_name_stays_unresolved(tmp_path):
    """The documented, deliberate limitation. ``PyYAML`` provides ``yaml``,
    but proving that needs installed package metadata this scanner never
    has for a target repo it does not install. Under-classify rather than
    assert a link that was not verified."""
    _write(tmp_path, "app.py", "import yaml\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("PyYAML"))
    assert _resolution_for(edges, "yaml") == "unresolved"


def test_non_python_ecosystem_declarations_do_not_grant_third_party(tmp_path):
    """Edges are Python-only, so only Python manifests can vouch for a
    Python import: an npm package sharing a name proves nothing."""
    _write(tmp_path, "app.py", "import lodash\n")
    manifests = [
        {"path": "package.json", "ecosystem": "npm", "declared_dependencies": ["lodash"]}
    ]
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=manifests)
    assert _resolution_for(edges, "lodash") == "unresolved"


def test_requirements_txt_ecosystem_also_vouches(tmp_path):
    """``pip`` (requirements.txt) and ``pypi`` (pyproject.toml) are both
    Python manifest ecosystems in this scanner's vocabulary."""
    _write(tmp_path, "app.py", "import requests\n")
    manifests = [
        {
            "path": "requirements.txt",
            "ecosystem": "pip",
            "declared_dependencies": ["requests"],
        }
    ]
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=manifests)
    assert _resolution_for(edges, "requests") == "third_party"


def test_no_manifests_argument_keeps_every_edge_unresolved(tmp_path):
    """Backwards-compatible default: without manifest evidence nothing can
    be vouched for, and the pre-existing labels stand unchanged."""
    _write(tmp_path, "app.py", "import sqlalchemy\n")
    edges, _ = _edges_for(tmp_path, ["app.py"])
    assert _resolution_for(edges, "sqlalchemy") == "unresolved"


def test_degraded_manifest_without_dependency_key_is_tolerated(tmp_path):
    """``parse_manifest`` returns a degraded result for an unparseable
    manifest; a missing/empty ``declared_dependencies`` must not raise."""
    _write(tmp_path, "app.py", "import sqlalchemy\n")
    manifests = [{"path": "pyproject.toml", "ecosystem": "pypi"}]
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=manifests)
    assert _resolution_for(edges, "sqlalchemy") == "unresolved"


def test_build_detail_passes_its_own_manifests_as_evidence(tmp_path):
    """End-to-end through the assembler: the manifests it already parses
    must reach the edge extractor, or the classification silently never
    fires in a real scan even though the extractor supports it."""
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        'dependencies = ["sqlalchemy>=2.0", "fastapi"]\n',
    )
    _write(tmp_path, "app.py", "import sqlalchemy\nimport mysterylib\nimport os\n")
    detail = build_detail(tmp_path, "HEAD", plain_dir=True)
    by_specifier = {e["raw_specifier"]: e["resolution"] for e in detail["import_edges"]}
    assert by_specifier["sqlalchemy"] == "third_party"
    assert by_specifier["mysterylib"] == "unresolved"
    assert by_specifier["os"] == "external"


def test_summary_edge_counts_break_out_third_party(tmp_path):
    """The summary tier is where an agent reads the graph's shape without
    loading every edge; a third-party count folded back into unresolved
    there would undo the whole point."""
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["sqlalchemy"]\n',
    )
    _write(tmp_path, "app.py", "import sqlalchemy\nimport mysterylib\nimport os\n")
    summary = summarize(build_detail(tmp_path, "HEAD", plain_dir=True))
    assert summary["edge_counts"]["third_party"] == 1
    assert summary["edge_counts"]["unresolved"] == 1
    assert summary["edge_counts"]["external"] == 1


def test_third_party_edge_keeps_the_full_edge_shape(tmp_path):
    """A relabelled edge is still a normal edge: null target, python lang,
    and the same confidence the unresolved classification carried."""
    _write(tmp_path, "app.py", "import sqlalchemy\n")
    edges, _ = _edges_for(tmp_path, ["app.py"], manifests=_pypi("sqlalchemy"))
    assert edges == [
        {
            "from_path": "app.py",
            "to_path": None,
            "raw_specifier": "sqlalchemy",
            "lang": "python",
            "resolution": "third_party",
            "confidence": "high",
        }
    ]
