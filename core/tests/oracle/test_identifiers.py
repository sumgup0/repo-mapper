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
from repomapper.render.blocks import render_markdown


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
    assert c.citations == sorted({"core/a.py", "core/b.py", "core/c.py"}) or set(c.citations) == {
        "core/a.py",
        "core/b.py",
        "core/c.py",
    }


def test_uppercase_src_prefix_is_still_a_citation():
    # The renderer passes any HTML comment through verbatim, so <!-- SRC: -->
    # reaches guide.html looking exactly as authoritative as <!-- src: -->.
    # Silently declining to validate it is the same false negative as not
    # seeing it at all.
    md = "<!-- SRC: core/a.py -->"
    c = extract_claims(md)
    assert c.citations == ["core/a.py"]


def test_multi_line_citation_extracts_every_path():
    # blocks.py explicitly advertises multi-line HTML comment support, so a
    # citation split across lines renders fine and must be validated.
    md = "<!-- src:\n  core/a.py,\n  core/b.py\n-->"
    c = extract_claims(md)
    assert c.citations == ["core/a.py", "core/b.py"]


def test_citation_example_inside_backticks_is_not_a_real_citation():
    # Documenting the citation syntax in prose must not manufacture a claim
    # about a file named "x". Real citations are never back-ticked --
    # blocks.py's comment detection is line-anchored, so a real one sits on
    # its own line.
    md = "Write a citation like `<!-- src: x -->` to cite a file."
    c = extract_claims(md)
    assert c.citations == []


def test_citation_inside_a_fenced_block_is_not_a_real_citation():
    md = "```text\n<!-- src: core/fabricated.py -->\n```\n"
    c = extract_claims(md)
    assert c.citations == []
    assert c.hard == []


def test_hard_dedupes_across_citation_and_mermaid():
    md = "<!-- src: core/a.py -->\n```mermaid\nflowchart TD\n  A[core/a.py] --> B[core/b.py]\n```\n"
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


# --- Renderer/oracle fence agreement (the split-brain guard) -----------------
#
# The oracle is only trustworthy if it scans EXACTLY the fences the renderer
# draws as diagrams: a fence the renderer draws but the oracle skips is a
# silent false negative (fabricated node labels ship with ok=true), and a
# fence the oracle scans but the renderer never draws is a false positive
# (hard failures for text nobody sees as a diagram). Every case below pins
# one edge of ``blocks.py``'s fence state machine and asserts the
# biconditional in both directions, so any future drift between the two
# modules' fence semantics fails here rather than in production.

_MERMAID_BODY = "flowchart TD\n  A[core/a.py] --> B[pkg.mod]"


def _fenced(opener: str, closer: str = "```") -> str:
    return f"{opener}\n{_MERMAID_BODY}\n{closer}\n"


def _renderer_and_oracle_agree(md: str) -> bool:
    """Assert renderer-drawn-as-mermaid == oracle-scanned-as-mermaid for ``md``.

    Returns which side of the biconditional this input lands on, so each
    caller can also pin down whether the fence is expected to be a diagram
    at all -- an agreeing pair of "no" answers is only meaningful if the
    test also says which answer it expected.
    """
    rendered_as_mermaid = '<pre class="mermaid">' in render_markdown(md)
    scanned_by_oracle = "core/a.py" in extract_claims(md).mermaid_refs
    assert rendered_as_mermaid == scanned_by_oracle, (
        f"renderer/oracle disagree: rendered={rendered_as_mermaid}, scanned={scanned_by_oracle} for:\n{md}"
    )
    return rendered_as_mermaid


def test_canonical_mermaid_fence_is_both_rendered_and_scanned():
    assert _renderer_and_oracle_agree(_fenced("```mermaid")) is True


def test_mermaid_fence_with_trailing_space_is_both_rendered_and_scanned():
    # The renderer's opener regex tolerates trailing whitespace, so this IS
    # a diagram; an oracle that missed it would let fabricated node labels
    # through with ok=true.
    assert _renderer_and_oracle_agree(_fenced("```mermaid ")) is True


def test_mermaid_fence_with_trailing_tab_is_both_rendered_and_scanned():
    assert _renderer_and_oracle_agree(_fenced("```mermaid\t")) is True


def test_indented_mermaid_opener_is_neither_rendered_nor_scanned():
    # The renderer's opener is line-anchored at column 0.
    assert _renderer_and_oracle_agree(_fenced("  ```mermaid")) is False


def test_four_backtick_mermaid_opener_is_neither_rendered_nor_scanned():
    assert _renderer_and_oracle_agree(_fenced("````mermaid", closer="````")) is False


def test_uppercase_mermaid_info_string_is_neither_rendered_nor_scanned():
    # The renderer compares the info string case-sensitively against
    # "mermaid", so ```MERMAID is an ordinary escaped code block.
    assert _renderer_and_oracle_agree(_fenced("```MERMAID")) is False


def test_mermaid_opener_with_extra_words_is_neither_rendered_nor_scanned():
    assert _renderer_and_oracle_agree(_fenced("```mermaid extra-words")) is False


def test_prose_backticks_ignore_every_fenced_block_not_just_mermaid():
    # A ```python fence's own delimiters pair up with back-ticks in the code
    # body and used to manufacture nonsense advisory tokens (the fence
    # marker plus whatever code text followed it). Only genuine prose
    # back-ticks belong in this channel.
    md = "Prose with `RealProseToken`.\n\n```python\ndef f():\n    return `a` + `b`\n```\n"
    c = extract_claims(md)
    assert c.prose_backticks == ["RealProseToken"]


def test_mermaid_opener_inside_a_python_fence_is_neither_rendered_nor_scanned():
    # A ```python block documenting mermaid syntax: the inner opener is body
    # text of the already-open fence, not a new fence.
    md = "```python\n```mermaid\n" + _MERMAID_BODY + "\n```\n```\n"
    assert _renderer_and_oracle_agree(md) is False


# --- sequenceDiagram participants (trial finding T21, 2026-12-18) ----------
#
# A participant line carries no brackets or quotes, so the label regex never
# saw it: a guide could name a nonexistent file as a participant and pass
# with no flag, while the same path in a flowchart hard-failed. The cookbook
# calls participants "the hard claims", so they are extracted here.


def _seq(*lines: str) -> str:
    return "```mermaid\nsequenceDiagram\n" + "\n".join(lines) + "\n```\n"


def test_sequence_participant_alias_label_is_extracted_as_a_mermaid_ref():
    c = extract_claims(_seq("  participant A as pkg/ghost.py", "  participant B as pkg/b.py", "  A->>B: call"))
    assert "pkg/ghost.py" in c.mermaid_refs
    assert "pkg/ghost.py" in c.hard


def test_sequence_participant_alias_id_is_plumbing_not_a_claim():
    c = extract_claims(_seq("  participant API as pkg/api.py", "  participant W as pkg/w.py", "  API->>W: go"))
    assert "API" not in c.mermaid_refs
    assert "W" not in c.mermaid_refs


def test_bare_sequence_participant_is_extracted_as_a_mermaid_ref():
    c = extract_claims(_seq("  participant pkg/ghost.py", "  participant pkg.worker"))
    assert "pkg/ghost.py" in c.mermaid_refs
    assert "pkg.worker" in c.mermaid_refs


def test_sequence_actor_and_create_participant_are_extracted():
    c = extract_claims(_seq("  actor U as pkg/user.py", "  create participant N as pkg/new.py", "  U->>N: make"))
    assert "pkg/user.py" in c.mermaid_refs
    assert "pkg/new.py" in c.mermaid_refs


def test_multi_word_sequence_alias_never_enters_the_checked_set():
    c = extract_claims(_seq("  participant GM as Gmail mailbox", "  participant OP as Operator", "  GM->>OP: mail"))
    assert "Gmail mailbox" not in c.mermaid_refs
    # A one-word alias is symbol-shaped, exactly like a one-word flowchart
    # label: extracted, and check() files it as advisory if unresolved.
    assert "Operator" in c.mermaid_refs


def test_undeclared_sequence_participant_named_in_a_message_is_extracted():
    # Mermaid creates a participant for any undeclared name a message uses
    # and displays the name itself, so it is the same claim as a bare
    # participant line.
    c = extract_claims(_seq("  participant C as Client", "  C->>pkg/ghost.py: call", "  pkg/ghost.py-->>C: done"))
    assert "pkg/ghost.py" in c.mermaid_refs
    assert "C" not in c.mermaid_refs


def test_sequence_message_with_activation_marker_extracts_the_target_name():
    c = extract_claims(_seq("  pkg/a.py->>+pkg/b.py: call", "  pkg/b.py-->>-pkg/a.py: done"))
    assert "pkg/a.py" in c.mermaid_refs
    assert "pkg/b.py" in c.mermaid_refs


def test_sequence_participant_with_metadata_block_extracts_the_bare_name():
    c = extract_claims(_seq('  participant pkg/db.py@{ "type": "database" }'))
    assert "pkg/db.py" in c.mermaid_refs
    assert 'pkg/db.py@{ "type": "database" }' not in c.mermaid_refs


def test_sequence_notes_and_blocks_contribute_no_participant_refs():
    c = extract_claims(
        _seq(
            "  participant A as Alpha side",
            "  participant B as Beta side",
            "  Note over A,B: handshake",
            "  loop every minute",
            "  A->>B: ping",
            "  end",
        )
    )
    assert c.mermaid_refs == []


def test_sequence_diagram_after_frontmatter_and_comments_is_still_recognized():
    md = "```mermaid\n---\ntitle: Flow\n---\n%% a comment\nsequenceDiagram\n  participant A as pkg/ghost.py\n```\n"
    c = extract_claims(md)
    assert "pkg/ghost.py" in c.mermaid_refs


def test_participant_shaped_line_in_a_flowchart_is_not_a_participant():
    c = extract_claims("```mermaid\nflowchart TD\n  participant pkg/ghost.py\n```\n")
    assert "pkg/ghost.py" not in c.mermaid_refs


def test_scan_citations_are_a_channel_of_their_own():
    """A map field is not a file, so it never enters the set checked against files."""
    claims = extract_claims("<!-- scan: detail.files, summary.stub_count -->\n<!-- src: core/a.py -->\n")
    assert claims.scan_fields == ["detail.files", "summary.stub_count"]
    assert claims.citations == ["core/a.py"]
    assert claims.hard == ["core/a.py"]


def test_every_extension_the_scanner_calls_code_looks_like_a_file():
    from repomapper.oracle.identifiers import _CODE_EXTENSIONS
    from repomapper.scan.languages import EXT_LANG

    assert set(EXT_LANG) == _CODE_EXTENSIONS
