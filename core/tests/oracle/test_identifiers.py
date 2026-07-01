"""Tests for claim extraction from a guide.md (Task 32).

``extract_claims`` is the first half of the identifier oracle (M8): it pulls
every checkable assertion out of a guide's raw Markdown text -- citations
(``<!-- src: ... -->`` / ``<!-- why: ... -->`` HTML comments), file/symbol-
shaped tokens inside ```mermaid fences, and bare back-ticked prose tokens --
without yet judging whether any of them are real. Validation against the
scanned repo-map.json is Task 33's job (``check``); this module only extracts.
"""

from __future__ import annotations

from repomapper.oracle.identifiers import Claims, extract_claims


def test_extract_claims_basic():
    md = (
        "See <!-- src: core/a.py, core/b.py --> and node.\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  A[core/a.py] --> B[pkg.mod]\n"
        "```\n"
        "The `Payment Gateway` is prose."
    )
    c = extract_claims(md)

    assert "core/a.py" in c.citations
    assert "core/b.py" in c.citations

    assert "core/a.py" in c.mermaid_refs  # looks like a file
    assert "pkg.mod" in c.mermaid_refs  # dotted-symbol-shaped, also captured

    # Prose backticks are a separate, soft-only channel.
    assert "Payment Gateway" in c.prose_backticks
    assert "Payment Gateway" not in c.hard
    assert "Payment Gateway" not in c.citations
    assert "Payment Gateway" not in c.mermaid_refs

    # hard is the deduplicated, sorted union of citations + mermaid_refs.
    assert set(c.hard) == {"core/a.py", "core/b.py", "pkg.mod"}
    assert c.hard == sorted(c.hard)


def test_extract_claims_returns_claims_dataclass():
    c = extract_claims("no claims here")
    assert isinstance(c, Claims)
    assert c.citations == []
    assert c.mermaid_refs == []
    assert c.prose_backticks == []
    assert c.hard == []


def test_citations_why_prefix_also_extracted():
    md = "<!-- why: core/x.py is the entrypoint -->"
    c = extract_claims(md)
    # "why:" comments name a path as their first token-ish content; the
    # extractor splits on commas same as "src:" -- a single-path why comment
    # yields the whole trailing content as one (whitespace-trimmed) entry,
    # so this is really just checking the comment is picked up at all.
    assert any("core/x.py" in citation for citation in c.citations)


def test_citations_split_on_commas_and_stripped():
    md = "<!-- src:  core/a.py ,core/b.py,  core/c.py  -->"
    c = extract_claims(md)
    assert c.citations == sorted({"core/a.py", "core/b.py", "core/c.py"}) or set(
        c.citations
    ) == {"core/a.py", "core/b.py", "core/c.py"}


def test_hard_dedupes_across_citation_and_mermaid():
    md = (
        "<!-- src: core/a.py -->\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  A[core/a.py] --> B[core/b.py]\n"
        "```\n"
    )
    c = extract_claims(md)
    # core/a.py appears in both citations and mermaid_refs, but hard is a
    # deduplicated union -- exactly one entry, not two.
    assert c.hard.count("core/a.py") == 1
    assert set(c.hard) == {"core/a.py", "core/b.py"}


def test_mermaid_does_not_capture_generic_keywords():
    md = "```mermaid\nflowchart TD\n  subgraph S\n  A --> B\n  end\n```\n"
    c = extract_claims(md)
    for keyword in ("flowchart", "TD", "subgraph", "end", "LR"):
        assert keyword not in c.mermaid_refs


def test_mermaid_bare_node_ids_not_captured_as_refs():
    # Bare, unlabeled node ids (A, B) inside a flowchart are not file- or
    # symbol-shaped claims about the repo -- they're just diagram plumbing.
    # Only bracketed/quoted label content is inspected for ref-shaped tokens.
    md = "```mermaid\nflowchart TD\n  A --> B\n```\n"
    c = extract_claims(md)
    assert c.mermaid_refs == []


def test_prose_backticks_outside_mermaid_and_citations_only():
    md = (
        "<!-- src: core/a.py -->\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  A[core/a.py] --> B[pkg.mod]\n"
        "```\n"
        "Some prose mentioning `core/a.py` again and `NewThing`."
    )
    c = extract_claims(md)
    # core/a.py is prose-backticked too, but it's also a hard claim via
    # citation/mermaid -- prose_backticks does not need to exclude it, since
    # prose_backticks is purely "what backtick tokens exist in prose text";
    # what matters is it never *contributes* to hard on its own.
    assert "NewThing" in c.prose_backticks
    assert "NewThing" not in c.hard


def test_multiple_mermaid_blocks_all_scanned():
    md = (
        "```mermaid\nflowchart TD\n  A[core/a.py] --> B[core/b.py]\n```\n"
        "some text\n"
        "```mermaid\nflowchart TD\n  C[core/c.py] --> D[pkg.sub]\n```\n"
    )
    c = extract_claims(md)
    assert set(c.mermaid_refs) == {"core/a.py", "core/b.py", "core/c.py", "pkg.sub"}


def test_no_citations_no_mermaid_only_prose():
    md = "Just a plain paragraph with `some_token` in it."
    c = extract_claims(md)
    assert c.citations == []
    assert c.mermaid_refs == []
    assert c.hard == []
    assert c.prose_backticks == ["some_token"]


def test_quoted_mermaid_node_labels_also_captured():
    md = '```mermaid\nflowchart TD\n  A["core/a.py"] --> B["pkg.mod"]\n```\n'
    c = extract_claims(md)
    assert "core/a.py" in c.mermaid_refs
    assert "pkg.mod" in c.mermaid_refs
