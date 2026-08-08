"""Structural lint for the M9 authored reference + playbook content.

Milestone 9's deliverables are authored prose, not code, so they cannot be
driven by TDD the way M1-M8 were: their acceptance criterion is human review.
What CAN be mechanized is the structure a reviewer would otherwise have to
re-check by hand on every edit, and that is exactly what this file does -- no
more. Every assertion here is cheap and structural:

- the file exists and is not empty (a deleted or stubbed-out reference file is
  a silent capability loss: the authoring model just gets less context and
  produces a worse guide, with nothing failing);
- it contains the section markers that milestone's task list promised, so a
  well-meaning restructure cannot quietly drop a whole required topic;
- it is ASCII-only, enforcing M9 authoring convention 1 (this content is read
  by an LLM and echoed into generated guides, so non-ASCII punctuation
  propagates outward into every guide the tool produces, and PowerShell 5.1
  misparses it in anything downstream that becomes a script);
- it starts with a single top-level ``# `` heading, so each file reads as one
  document rather than a fragment.

Deliberately NOT checked: anything semantic. This lint must never grow into a
prose linter that asserts *what a section says* -- that is the human reviewer's
job, and a test that pins wording would make every legitimate rewording a red
build for no safety gain.

The markers below are substrings, matched literally. Keep them to the exact
heading text of the required sections so a rename shows up as one obvious
failure rather than a puzzle.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_CORE = Path(__file__).resolve().parents[1]

# path (relative to core/) -> required section markers.
# Extended by each M9 task as it lands its files.
_REQUIRED_SECTIONS: dict[str, tuple[str, ...]] = {
    "reference/honesty-rules.md": (
        "## Untrusted data: the DATA fence",
        "## No verdict laundering",
        "## Secret redaction policy",
        "## Confidence tags",
        "## Citation discipline",
        "## Reference preference",
        "## The under-draw rule",
        "## The deterministic trust contract",
        "[verified]",
        "[inferred]",
        "[unverifiable]",
        "<!-- src:",
        "<!-- why:",
    ),
    "reference/diagram-cookbook.md": (
        "## Budget: how many diagrams",
        "## The ~25-node cap",
        "## Type-unlock rules",
        "## Label discipline",
        "## Pattern: flowchart",
        "## Pattern: sequenceDiagram",
        "## Pattern: erDiagram",
        "## Pattern: stateDiagram-v2",
        "## Pattern: mindmap",
        "## Pattern: block-beta",
        "```mermaid",
        "(external)",
    ),
    "reference/archetype-pipeline.md": (
        "## When this archetype applies",
        "## Structural rules of the outline",
        "## The outline",
        "## The per-stage significance table",
        "## The worked end-to-end example (required)",
        "## Diagram budget for this archetype",
        "## Overview",
        "## Architecture",
        "## Module graph",
        "## Run locally",
        "## Understanding checklist",
        "8-16+",
        "~25-node cap",
    ),
    "reference/archetype-web-api.md": (
        "## When this archetype applies",
        "## Structural rules",
        "## The outline",
        "## Worked example",
        "## Diagram budget for this archetype",
        "## Run locally",
        "## Understanding checklist",
        "6-10 diagrams",
        "~25-node cap",
    ),
    "reference/archetype-library.md": (
        "## When this archetype applies",
        "## Structural rules",
        "## The outline",
        "## Worked example",
        "## Diagram budget for this archetype",
        "## Run locally",
        "## Understanding checklist",
        "2-4 diagrams",
        "~25-node cap",
    ),
    "reference/archetype-cli.md": (
        "## When this archetype applies",
        "## Structural rules",
        "## The outline",
        "## Worked example",
        "## Diagram budget for this archetype",
        "## Run locally",
        "## Understanding checklist",
        "3-5 diagrams",
        "~25-node cap",
    ),
    "reference/archetype-monorepo.md": (
        "## When this archetype applies",
        "## Structural rules",
        "## The outline",
        "## Worked example",
        "## Diagram budget for this archetype",
        "## Run locally",
        "## Understanding checklist",
        "block-beta",
        "~25-node cap",
    ),
    "reference/repo-map-schema.md": (
        "## The envelope",
        "## The two tiers",
        "## `truncation_applied` and the conditional shapes",
        "## `detail` field by field",
        "### `import_edges[]`",
        "### `manifests[]`",
        "### The `\"(external)\"` sentinel",
        "to_path",
        "git_ref",
    ),
    "playbook/phases.md": (
        "## Phase 0",
        "## Phase 1",
        "## Phase 2",
        "## Phase 3",
        "## Phase 4",
        "## Phase 5",
        "## Phase 6",
        "## Phase 7",
        "## STOP - GATE A",
        "## STOP - GATE B",
        "## Resumability",
        "### Field-by-field provenance",
        "STRONG",
        "WEAK",
        "NONE",
        "${CLAUDE_PLUGIN_ROOT}",
        "coverage-oracle.json",
    ),
    "playbook/roadmap.md": (
        "## Deferred capabilities",
        "### PR-level mode",
        "### Deep mode",
        "### Codex adapter",
        "## Watch items",
        "out of v1 scope",
    ),
}

_ALL_FILES = sorted(_REQUIRED_SECTIONS)


def _read(relative_path: str) -> str:
    return (_CORE / relative_path).read_text(encoding="utf-8")


@pytest.mark.parametrize("relative_path", _ALL_FILES)
def test_authored_file_exists_and_is_not_empty(relative_path: str):
    path = _CORE / relative_path
    assert path.is_file(), f"missing authored M9 file: core/{relative_path}"
    assert path.stat().st_size > 0, f"empty authored M9 file: core/{relative_path}"


@pytest.mark.parametrize("relative_path", _ALL_FILES)
def test_authored_file_contains_every_required_section_marker(relative_path: str):
    text = _read(relative_path)
    missing = [
        marker
        for marker in _REQUIRED_SECTIONS[relative_path]
        if marker not in text
    ]
    assert not missing, f"core/{relative_path} is missing required markers: {missing}"


@pytest.mark.parametrize("relative_path", _ALL_FILES)
def test_authored_file_is_ascii_only(relative_path: str):
    """M9 authoring convention 1: ASCII punctuation only in authored content."""
    raw = (_CORE / relative_path).read_bytes()
    offenders = sorted({byte for byte in raw if byte > 0x7F})
    assert not offenders, (
        f"core/{relative_path} contains {len(offenders)} distinct non-ASCII byte "
        f"value(s): {[hex(b) for b in offenders]}"
    )


@pytest.mark.parametrize("relative_path", _ALL_FILES)
def test_authored_file_has_exactly_one_top_level_heading_and_starts_with_it(
    relative_path: str,
):
    lines = _read(relative_path).split("\n")
    h1_lines = [line for line in lines if line.startswith("# ")]
    assert len(h1_lines) == 1, (
        f"core/{relative_path} must have exactly one '# ' heading, found "
        f"{len(h1_lines)}"
    )
    assert lines[0].startswith("# "), (
        f"core/{relative_path} must open with its '# ' title line"
    )
