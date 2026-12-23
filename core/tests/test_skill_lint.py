"""Structural lint for the M10 adapter file.

Like ``test_reference_lint.py``, this covers authored prose whose acceptance
criterion is human review. It mechanizes only what a reviewer would otherwise
re-check by hand on every edit, and it deliberately checks nothing semantic --
it must never grow into a prose linter that pins wording.

What is worth mechanizing here, and why:

- **Length.** ``SKILL.md`` is a one-screen orchestration index by design (task
  40). Every line it grows is a line the authoring model reads on every single
  invocation instead of reading the playbook it points at, so the leanness is a
  real property and not a style preference.
- **Frontmatter.** ``name`` and ``description`` are what Claude Code discovers
  the skill by; the description is the trigger surface, so a rewrite that drops
  the user-facing synonyms silently makes the skill undiscoverable.
- **No ``${CLAUDE_PLUGIN_ROOT}`` inside the frontmatter block.** Confirmed by
  the 2026-08-05 audit (design section 14): the placeholder substitutes in skill
  *content* but NOT in frontmatter fields, where it would be passed through
  literally and silently never match.
- **Both STOP gate markers.** The gates are the only two points where a human
  steers; losing one from the index is the failure mode the whole design is
  built to prevent.
- **No dead references.** Every ``${CLAUDE_PLUGIN_ROOT}/core/...`` path the
  adapter names must exist on disk when the placeholder is mapped to the repo
  root. A pointer-shaped file is worth exactly as much as its pointers resolve.
- **The plugin root, as a relative path.** Codex does not fill in the
  placeholder, so ``SKILL.md`` also says where the root is relative to itself.
  That path must resolve, or the skill cannot find ``core/`` there.
- **ASCII-only**, per the M9 authoring convention: this content is read by an
  LLM and echoed outward, and PowerShell 5.1 misparses non-ASCII downstream.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SKILL_MD = _REPO_ROOT / "skills" / "repo-mapper" / "SKILL.md"

# A one-screen index. 150 is the target from task 40; 160 is the hard ceiling,
# leaving a little room without letting the file drift into a second manual.
_MAX_SKILL_LINES = 160

# User-facing synonyms the description exists to be discovered by. At least
# three must survive any rewording -- not all six, so the description stays
# writable as prose rather than a keyword list.
#
# Every entry must be something a USER would plausibly type. This list carried
# "reference-style guide" until 2026-08-08: The reference app is the golden sample this tool was
# validated against, not the product, so the phrase named an internal reference
# nobody outside the project could know to ask for. A trigger phrase that only
# its author would type is a dead entry in a discovery surface.
_TRIGGER_PHRASES = (
    "architecture guide",
    "how does this repo work",
    "map the codebase",
    "onboarding doc",
    "codebase overview",
    "document this repository",
)
_MIN_TRIGGER_PHRASES = 3

_PLUGIN_ROOT_PLACEHOLDER = "${CLAUDE_PLUGIN_ROOT}"
_PLUGIN_ROOT_PATH_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/core/[A-Za-z0-9_./-]+")

_AUTHORED_FILES = (_SKILL_MD,)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _frontmatter(text: str) -> str:
    """Return the YAML frontmatter block, without its ``---`` delimiters."""
    assert text.startswith("---\n"), "SKILL.md must open with a YAML frontmatter block"
    closing = text.index("\n---\n", 3)
    return text[4:closing]


@pytest.mark.parametrize("path", _AUTHORED_FILES, ids=lambda p: p.name)
def test_authored_adapter_file_exists_and_is_not_empty(path: Path):
    assert path.is_file(), f"missing authored M10 file: {path}"
    assert path.stat().st_size > 0, f"empty authored M10 file: {path}"


@pytest.mark.parametrize("path", _AUTHORED_FILES, ids=lambda p: p.name)
def test_authored_adapter_file_is_ascii_only(path: Path):
    raw = path.read_bytes()
    offenders = sorted({byte for byte in raw if byte > 0x7F})
    assert not offenders, (
        f"{path.name} contains non-ASCII bytes {offenders}; authored content is ASCII-only (M9 authoring convention 1)"
    )


def test_skill_md_is_one_screen():
    line_count = len(_read(_SKILL_MD).splitlines())
    assert line_count <= _MAX_SKILL_LINES, (
        f"SKILL.md is {line_count} lines, over the {_MAX_SKILL_LINES}-line ceiling. "
        "It is an index; move detail into core/playbook/phases.md."
    )


def test_skill_md_frontmatter_declares_name_and_description():
    frontmatter = _frontmatter(_read(_SKILL_MD))
    assert re.search(r"^name:\s*repo-mapper\s*$", frontmatter, re.MULTILINE)
    assert re.search(r"^description:\s*\S", frontmatter, re.MULTILINE)


def test_skill_md_description_carries_the_discovery_synonyms():
    frontmatter = _frontmatter(_read(_SKILL_MD)).lower()
    present = [phrase for phrase in _TRIGGER_PHRASES if phrase.lower() in frontmatter]
    assert len(present) >= _MIN_TRIGGER_PHRASES, (
        f"SKILL.md description names only {present}; at least "
        f"{_MIN_TRIGGER_PHRASES} of {list(_TRIGGER_PHRASES)} must survive a rewording"
    )


def test_skill_md_frontmatter_never_uses_the_plugin_root_placeholder():
    """It does not substitute in frontmatter -- it would pass through literally."""
    frontmatter = _frontmatter(_read(_SKILL_MD))
    assert _PLUGIN_ROOT_PLACEHOLDER not in frontmatter


def test_skill_md_points_into_the_shared_core():
    assert _PLUGIN_ROOT_PATH_RE.search(_read(_SKILL_MD)), "SKILL.md must reference core/ through ${CLAUDE_PLUGIN_ROOT}"


@pytest.mark.parametrize("gate", ["STOP - GATE A", "STOP - GATE B"])
def test_skill_md_keeps_both_gates_loud(gate: str):
    assert gate in _read(_SKILL_MD), f"SKILL.md lost the {gate} marker"


def test_skill_md_has_no_dead_core_references():
    text = _read(_SKILL_MD)
    referenced = sorted(set(_PLUGIN_ROOT_PATH_RE.findall(text)))
    assert referenced, "expected at least one ${CLAUDE_PLUGIN_ROOT}/core/... reference"
    missing = [
        reference
        for reference in referenced
        if not (_REPO_ROOT / reference.removeprefix(f"{_PLUGIN_ROOT_PLACEHOLDER}/").rstrip(".")).exists()
    ]
    assert not missing, f"SKILL.md references paths that do not exist: {missing}"


def test_skill_md_locates_the_plugin_root_without_the_placeholder():
    """A runtime that leaves the placeholder alone has only this path to go by."""
    relative = re.findall(r"`((?:\.\./)+core/[A-Za-z0-9_./-]+)`", _read(_SKILL_MD))
    assert relative, "SKILL.md must give a path to core/ relative to its own folder"
    missing = [path for path in relative if not (_SKILL_MD.parent / path).is_file()]
    assert not missing, f"SKILL.md gives relative paths that do not resolve: {missing}"
