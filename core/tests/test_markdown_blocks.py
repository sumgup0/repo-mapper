"""Tests for repomapper.markdown_blocks: the block structure every reader of a guide shares."""

from __future__ import annotations

from repomapper.markdown_blocks import Comment, Fence, Heading, Line, split_blocks


def test_each_kind_of_block_is_named_in_document_order():
    md = "# Title\ntext\n<!-- src: a.py -->\n```mermaid\ngraph LR\n```\n"

    assert split_blocks(md) == [
        Heading("# Title", 1, "Title"),
        Line("text"),
        Comment(["<!-- src: a.py -->"]),
        Fence("mermaid", "graph LR"),
        Line(""),
    ]


def test_a_comment_block_runs_to_the_line_that_closes_it():
    assert split_blocks("  <!-- a\n```mermaid\n## b\n-->\nafter") == [
        Comment(["  <!-- a", "```mermaid", "## b", "-->"]),
        Line("after"),
    ]


def test_an_unclosed_comment_block_takes_the_rest_of_the_text():
    assert split_blocks("<!-- a\n## b") == [Comment(["<!-- a", "## b"])]


def test_an_opener_inside_an_open_fence_is_body_text():
    assert split_blocks("```python\n```mermaid\n## x\n<!-- c -->\n```\n```") == [
        Fence("python", "```mermaid\n## x\n<!-- c -->"),
        Fence("", ""),
    ]


def test_an_unclosed_fence_holds_everything_after_its_opener():
    assert split_blocks("```\na\nb") == [Fence("", "a\nb")]


def test_lines_that_only_look_like_a_fence_opener_are_plain_lines():
    for line in ("  ```mermaid", "```mermaid extra", "text ```"):
        assert split_blocks(line) == [Line(line)]
    # Four backticks open a fence whose info string starts with a backtick.
    assert split_blocks("````mermaid") == [Fence("`mermaid", "")]


def test_a_heading_has_one_to_four_hashes_then_whitespace():
    assert split_blocks("#### d\n##### e\n##\n#x\n## ") == [
        Heading("#### d", 4, "d"),
        Line("##### e"),
        Line("##"),
        Line("#x"),
        Heading("## ", 2, ""),
    ]
