"""Tests for ``core/schema/repo-map.schema.json`` itself (Task 25).

This file only checks the schema *document* is well-formed JSON and carries
the disclosure comment the M5-review integration note requires (see
``docs/plans/2026-06-27-repo-mapper-implementation.md``, Milestone 6 / Task
25: the JSON Schema is docs/editor-only and necessarily more permissive than
``repomapper.scan.validate.validate()`` on the truncation-conditional item
shapes of ``import_edges[]``/``manifests[]`` -- deliberately not re-validated
here against a JSON-Schema-spec library, since this project does not add
``jsonschema`` as a dependency (runtime *or* dev). Structural enforcement
tests for the real map shape live in ``core/tests/scan/test_validate.py``,
against ``repomapper.scan.validate.validate()`` -- the actual source of
truth.
"""

from __future__ import annotations

import json
from pathlib import Path

_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "schema" / "repo-map.schema.json"
)


def test_schema_file_is_valid_json():
    data = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)


def test_schema_declares_draft_07():
    data = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert data.get("$schema") == "http://json-schema.org/draft-07/schema#"


def test_schema_discloses_it_is_not_the_enforcement_mechanism():
    """The schema must state, in a machine-visible field (JSON Schema has no
    ``//`` comment syntax), that it is illustrative/permissive on the
    truncation-conditional shapes and that validate.py is the real
    contract -- so a reader doesn't mistake this file for the complete
    enforced contract (M5 integration note)."""
    data = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    disclosure = data.get("$comment", "") + data.get("description", "")
    assert "validate" in disclosure.lower()
    assert "truncation_applied" in disclosure

    lower = disclosure.lower()
    assert "permissive" in lower or "illustrative" in lower


def test_schema_covers_all_documented_top_level_fields():
    data = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    properties = data.get("properties", {})
    for key in (
        "schema_version",
        "repo_root",
        "git_ref",
        "generated_at",
        "tool_versions",
        "truncation_applied",
        "pruning_notes",
        "summary",
        "detail",
    ):
        assert key in properties, f"schema missing top-level property: {key}"
