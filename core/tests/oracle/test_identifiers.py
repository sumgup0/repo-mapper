"""Tests for claim extraction from a guide.md (Task 32).

``extract_claims`` is the first half of the identifier oracle (M8): it pulls
every checkable assertion out of a guide's raw Markdown text -- citations
(``<!-- src: ... -->`` / ``<!-- why: ... -->`` HTML comments), file/symbol-
shaped tokens inside ```mermaid fences, and bare back-ticked prose tokens --
without yet judging whether any of them are real. Validation against the
scanned repo-map.json is Task 33's job (``check``); this module only extracts.
"""

from __future__ import annotations

import random
import re
import time

import pytest
from repomapper.markdown_blocks import split_trailing_comment
from repomapper.oracle.identifiers import Claims, _citation_matches, extract_claims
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


# --- Back-ticks never delete a real citation (audit S1/B-series, 2026-12-22) --
#
# Inline code spans are stripped so a citation shown as a prose EXAMPLE is not a
# claim. Before this, the span pattern could pair backticks across lines and
# paragraphs, and it also ran inside real comment blocks, so a citation the
# renderer emits verbatim was never checked.

_STRAY_FENCE_REPRO = (
    "Diagrams go in a ```mermaid fence.\n\n<!-- src: core/fabricated.py -->\n\nSee `core/a.py` for more.\n"
)


@pytest.mark.parametrize(
    ("md", "expected"),
    [
        (_STRAY_FENCE_REPRO, ["core/fabricated.py"]),
        ("Claim.\n<!-- src: `fake/file.py` -->", ["fake/file.py"]),
        ("An odd ` backtick here.\n\n<!-- src: core/a.py -->\n\nMore prose.\n", ["core/a.py"]),
        ("One ` here.\n\n<!-- src: core/a.py -->\n\nAnother ` here.\n", ["core/a.py"]),
        ("Uses `foo` here. <!-- src: core/a.py -->", ["core/a.py"]),
        ("Write it like `<!-- src: x -->`. <!-- src: core/real.py -->", ["core/real.py"]),
        ("<!-- src: `core/a.py`, core/b.py, `` -->", ["core/a.py", "core/b.py"]),
    ],
)
def test_backticks_never_hide_or_mangle_a_citation_the_renderer_emits(md, expected):
    assert extract_claims(md).citations == expected


def test_renderer_emits_and_oracle_checks_a_citation_after_a_stray_triple_backtick():
    assert "<!-- src: core/fabricated.py -->" in render_markdown(_STRAY_FENCE_REPRO)
    assert "core/fabricated.py" in extract_claims(_STRAY_FENCE_REPRO).citations


# --- Unlabelled flowchart tokens are displayed, so they are claims ------------
#
# Mermaid draws an unlabelled node id as the node's text, so `core/fake.py -->
# pkg.fake_mod` claims both. Only single tokens with a "/" or "." count; an id
# that receives a label anywhere displays the label instead.


_CD = ["core/c.py", "core/d.py"]


def _flow(*lines: str, header: str = "flowchart LR") -> str:
    return "```mermaid\n" + header + "\n" + "\n".join(lines) + "\n```\n"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (("  core/fake.py --> pkg.fake_mod",), ["core/fake.py", "pkg.fake_mod"]),
        (("  core/a.py-->core/b.py",), ["core/a.py", "core/b.py"]),
        (("  core/a.py --> core/b.py & core/c.py",), ["core/a.py", "core/b.py", "core/c.py"]),
        (("  core/a.py --> core/b.py;",), ["core/a.py", "core/b.py"]),
        (("  core/a.py:::hot --> B",), ["core/a.py"]),
        (("  A -->|core/cfg.yaml| B",), ["core/cfg.yaml"]),
        (("  subgraph core/scan", "  A --> B", "  end"), ["core/scan"]),
        (("  core/a.py -.-> core/b.py", "  core/c.py ==> core/d.py"), ["core/a.py", "core/b.py", *_CD]),
        (("  core/a.py <--> core/b.py", "  core/c.py --o core/d.py"), ["core/a.py", "core/b.py", *_CD]),
    ],
)
def test_unlabelled_flowchart_token_with_a_slash_or_dot_is_a_mermaid_ref(lines, expected):
    assert extract_claims(_flow(*lines)).mermaid_refs == expected


def test_graph_header_behaves_like_flowchart_for_unlabelled_tokens():
    assert extract_claims(_flow("  core/fake.py --> pkg.fake_mod", header="graph TD")).mermaid_refs == [
        "core/fake.py",
        "pkg.fake_mod",
    ]


def test_flowchart_id_that_receives_a_label_anywhere_is_not_a_claim():
    c = extract_claims(_flow('  core/x.py["Scanner"] --> B', "  core/x.py --> C"))
    assert c.mermaid_refs == ["Scanner"]


@pytest.mark.parametrize(
    "lines",
    [
        ("  A -->|imports| B",),
        ("  A -->|reads the config/settings| B",),
        ("  subgraph Scanner", "  end"),
        ("  subgraph s1 [Scan stage]", "  end"),
        ('  subgraph "Scan stage"', "  end"),
        ("  style A fill:#f9f,stroke:#333,stroke-width:4px",),
        ("  classDef hot fill:#f96",),
        ("  linkStyle 0 stroke:#f66,stroke-width:2px",),
        ("  direction LR",),
        ("  %% see core/x.py",),
    ],
)
def test_flowchart_lines_that_display_no_slashed_or_dotted_token_contribute_nothing(lines):
    assert extract_claims(_flow(*lines)).mermaid_refs == []


def test_flowchart_click_directive_contributes_no_unlabelled_token():
    refs = extract_claims(_flow('  click core/a.py href "https://example.com/x.html"')).mermaid_refs
    assert "core/a.py" not in refs


def test_sequence_message_line_is_not_read_as_a_flowchart_statement():
    # A message's endpoints are participants, extracted by the sequence path
    # alone; the flowchart walker would also split "->>" differently.
    c = extract_claims(_seq("  a.py->>b.py: call"))
    assert c.mermaid_refs == ["a.py", "b.py"]


# --- Line-break tags and shape slashes are label syntax, not paths ------------


@pytest.mark.parametrize("tag", ["<br/>", "<br>", "<BR />"])
def test_line_break_tag_in_a_concept_label_contributes_no_mermaid_ref(tag):
    md = _flow(f'  A["Deterministic scanner{tag}walks the tree"]')
    assert extract_claims(md).mermaid_refs == []


def test_paths_joined_by_a_line_break_tag_are_still_one_claim():
    assert extract_claims(_flow('  A["core/a.py<br/>core/b.py"]')).mermaid_refs == ["core/a.py core/b.py"]


@pytest.mark.parametrize("node", ["E[/core/www.py/]", "E[\\core/www.py\\]", "E[/core/www.py\\]", "E[\\core/www.py/]"])
def test_parallelogram_and_trapezoid_slashes_are_not_part_of_the_label(node):
    assert extract_claims(_flow(f"  {node}")).mermaid_refs == ["core/www.py"]


def test_backticked_entry_in_a_comment_that_ends_a_prose_line_is_still_a_citation():
    # The renderer splits this line and emits the comment verbatim, so the
    # backticks are inside a real citation, not around a prose example.
    md = "The scanner walks files. <!-- src: `core/fabricated.py` -->"

    assert "<!-- src: `core/fabricated.py` -->" in render_markdown(md).split("\n")
    assert extract_claims(md).citations == ["core/fabricated.py"]


def test_asymmetric_flowchart_shape_does_not_become_a_bare_token():
    # "A>text]" is a labelled node in a shape the walker does not model; its
    # leftover "A>core/x.py]" must not be checked as if it were a node id.
    md = "```mermaid\nflowchart LR\n  A>core/x.py] --> B\n```\n"

    assert extract_claims(md).mermaid_refs == []


@pytest.mark.parametrize(
    "body",
    [
        "graph LR; core/fake.py --> B",
        "flowchart LR\n  style A fill:#fff; core/fake.py --> B",
        "flowchart LR\n  A --> B; core/fake.py --> C;",
    ],
)
def test_a_flowchart_statement_after_a_semicolon_is_read_like_one_on_its_own_line(body):
    md = f"```mermaid\n{body}\n```\n"

    assert extract_claims(md).mermaid_refs == ["core/fake.py"]


def test_a_semicolon_inside_a_quoted_flowchart_label_does_not_start_a_statement():
    md = '```mermaid\nflowchart LR\n  A["first; core/x.py --> B"] --> C\n```\n'

    assert "core/x.py" not in extract_claims(md).mermaid_refs


# --- Citation and trailing-comment scanners in linear time (audit, 2026-12-22) ---
#
# The patterns the scanners replaced, kept as the reference they must equal.
# Each unclosed "<!-- src:" made the lazy group scan to the end of the text, so
# many of them cost time growing with the square of the guide's size.
OLD_CITATION_RE = re.compile(r"<!--\s*(src|why|scan)\s*:\s*(.*?)\s*-->", re.IGNORECASE | re.DOTALL)
OLD_TRAILING_HTML_COMMENT_RE = re.compile(r"^(?P<text>.*\S)\s*(?P<comment><!--(?!-?>)(?:(?!--!?>).)*-->)\s*$")

_SCANNER_PIECES = ["<!--", "-->", "--!>", "<!-->", "src:", "SRC :", "why:", "scan:", "x:", " ", "\n", "a.py", ",", "`"]
_SCANNER_PIECES += ["-", ">"]


def _random_scanner_inputs(count: int) -> list[str]:
    rng = random.Random(0)
    return ["".join(rng.choice(_SCANNER_PIECES) for _ in range(rng.randint(1, 12))) for _ in range(count)]


def test_citation_scanner_finds_exactly_what_the_old_citation_pattern_found():
    for text in _random_scanner_inputs(5000):
        expected = [(m.start(), m.end(), m.group(1), m.group(2)) for m in OLD_CITATION_RE.finditer(text)]
        assert _citation_matches(text) == expected, repr(text)


def test_trailing_comment_split_equals_the_old_trailing_comment_pattern_on_single_lines():
    for text in _random_scanner_inputs(5000):
        if "\n" in text:
            continue
        match = OLD_TRAILING_HTML_COMMENT_RE.match(text)
        expected = None if match is None else (match.group("text"), match.group("comment"))
        assert split_trailing_comment(text) == expected, repr(text)


def test_trailing_comment_split_falls_back_to_an_earlier_opener_as_the_old_pattern_did():
    # The last "<!--" here cannot open a comment ("<!-->" is a whole empty
    # comment), so the comment starts at the first one.
    assert split_trailing_comment("a <!-- b <!-->") == ("a", "<!-- b <!-->")


@pytest.mark.parametrize("md", ["<!-- src: " * 200_000, "<!-- src: a.py\n" * 150_000], ids=["one-line", "one-per-line"])
def test_many_unclosed_citation_openers_are_scanned_in_linear_time(md):
    started = time.perf_counter()
    extract_claims(md)
    assert time.perf_counter() - started < 2.0
