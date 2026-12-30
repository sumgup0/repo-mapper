"""Extract the file- and symbol-shaped tokens that fenced mermaid bodies display.

These feed the oracle's ``mermaid_refs`` channel: node labels, sequence-diagram
participant names and unlabelled flowchart tokens. See ``repomapper.oracle.claims``
for what each channel means and how ``check`` treats it.
"""

from __future__ import annotations

import re

# Node/edge label content: text inside [...], (...), {...}, or "..." --
# Mermaid's own node-shape and label delimiters. This deliberately targets
# *label* content only (what a node is displayed as / annotated with), not
# bare node ids or arrows, so plumbing like "A --> B" never contributes a
# ref merely because "A" and "B" exist.
_MERMAID_LABEL_RE = re.compile(r'[\[({]"?([^\[\]({})"]+?)"?[\])}]|"([^"]+)"')

# A line-break tag inside a label is layout, not text: without this the "/" of
# "<br/>" made a multi-word concept label look like a path and hard-fail.
_LINE_BREAK_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)

# A ref-shaped token: looks like a file path (handled separately, see
# _looks_like_file_ref) or a dotted/bare Python-identifier-style symbol
# (`pkg.mod`, `manifests`, `a.b.c`). This is deliberately permissive about
# what counts as "symbol-shaped" at the extraction stage -- Task 33's
# ``check`` is what actually decides whether a given token resolves to
# anything real; extraction only needs to avoid capturing obvious Mermaid
# syntax/keywords and punctuation-heavy label prose.
_DOTTED_SYMBOL_RE = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)*$")

# Mermaid syntax keywords / directions that must never be treated as a ref
# even though they are bare identifier-shaped tokens. Not exhaustive of all
# Mermaid syntax -- just the common flowchart/sequence-diagram vocabulary
# likely to appear as a bare (non-bracketed) word that _MERMAID_LABEL_RE
# might otherwise be tempted to match if used more loosely; kept as an
# explicit denylist since _MERMAID_LABEL_RE already restricts matching to
# label content, not bare words, so this is a second, defense-in-depth
# filter rather than the primary mechanism.
# fmt: off
_MERMAID_KEYWORDS = frozenset(
    {
        "flowchart", "graph", "sequencediagram", "classdiagram", "statediagram",
        "erdiagram", "gantt", "pie", "journey", "gitgraph",
        "td", "tb", "bt", "rl", "lr",
        "subgraph", "end", "participant", "actor", "note", "loop", "alt",
        "else", "opt", "par", "and", "rect", "activate", "deactivate",
        "class", "state", "click", "style", "classdef", "linkstyle",
    }
)
# fmt: on

# Recognized code-file extensions, for deciding whether a mermaid label or
# citation token "looks like a file" (contains a "/" is the other, stronger
# signal -- this extension list is the fallback for a bare filename with no
# directory component, e.g. a mermaid node labeled just "utils.py"). Mirrors
# repomapper.scan.languages.EXT_LANG's key set rather than importing it
# directly, since that dict is keyed for a different purpose (extension ->
# language name) and this only needs the key set; duplicating a short,
# stable list here avoids coupling this module's "does this look like a
# file" heuristic to languages.py's exact dict shape.
# fmt: off
_CODE_EXTENSIONS = frozenset(
    {
        "py", "js", "jsx", "mjs", "cjs", "ts", "tsx", "go", "rs", "java",
        "rb", "php", "cs", "kt", "swift", "c", "h", "cc", "cpp", "hpp", "sh",
        "yaml", "yml", "toml", "json", "md",
    }
)
# fmt: on


def _looks_like_file_ref(token: str) -> bool:
    """True if ``token`` looks like a file path (has a "/" or a code extension)."""
    if "/" in token:
        return True
    if "." in token:
        ext = token.rsplit(".", 1)[-1].lower()
        return ext in _CODE_EXTENSIONS
    return False


def _looks_like_symbol_ref(token: str) -> bool:
    """True if ``token`` looks like a dotted or bare Python-identifier symbol.

    Matches ``pkg.mod``, ``manifests``, ``a.b.c`` -- but excludes Mermaid's
    own syntax keywords (see ``_MERMAID_KEYWORDS``), checked
    case-insensitively since Mermaid keywords are conventionally written
    however the diagram author likes (``TD``, ``td``, ``Flowchart``, ...).
    """
    if not _DOTTED_SYMBOL_RE.match(token):
        return False
    return token.lower() not in _MERMAID_KEYWORDS


def extract_mermaid_refs(mermaid_bodies: list[str]) -> list[str]:
    """Extract file-/symbol-shaped label tokens from every ```mermaid fence body.

    Takes the fence bodies ``_scan_fences`` collected (not raw Markdown), so
    the set of fences inspected is exactly the set the renderer draws as
    diagrams. Bracketed/quoted node label content is inspected (see
    ``_MERMAID_LABEL_RE``), after ``_normalize_label``; so are the displayed
    participant names of a sequence diagram and the unlabelled tokens a
    flowchart displays. A token is kept as a ref only if it looks like a file
    path or a dotted/bare symbol and is not a Mermaid syntax keyword.
    """
    refs: list[str] = []
    for fence_body in mermaid_bodies:
        for match in _MERMAID_LABEL_RE.finditer(fence_body):
            label = _normalize_label(match.group(1) or match.group(2) or "")
            if not label:
                continue
            if _looks_like_file_ref(label) or _looks_like_symbol_ref(label):
                refs.append(label)
        diagram_type = _diagram_type(fence_body)
        if diagram_type == "sequencediagram":
            for name in _extract_sequence_participants(fence_body):
                if name and (_looks_like_file_ref(name) or _looks_like_symbol_ref(name)):
                    refs.append(name)
        elif diagram_type == "graph" or diagram_type.startswith("flowchart"):
            for token in _extract_flowchart_bare_tokens(fence_body):
                if _looks_like_file_ref(token) or _looks_like_symbol_ref(token):
                    refs.append(token)
    return refs


def _normalize_label(label: str) -> str:
    """The text a label displays: line-break tags become spaces, shape slashes go.

    ``[/text/]``, ``[\\text\\]``, ``[/text\\]`` and ``[\\text/]`` are Mermaid's
    parallelogram and trapezoid shapes; the outer slashes draw the shape and are
    not part of the text.
    """
    label = _LINE_BREAK_TAG_RE.sub(" ", label).strip()
    if len(label) > 2 and label[0] in "/\\" and label[-1] in "/\\":
        label = label[1:-1].strip()
    return label


# --- sequenceDiagram participants (trial finding T21, 2026-12-18) ----------
#
# A participant line has no brackets or quotes, so _MERMAID_LABEL_RE never
# sees it: before this, a guide could name a nonexistent file as a
# participant and pass with no flag, while the same path as a flowchart node
# hard-failed. The cookbook calls participants "the hard claims".
#
# What is displayed is what is claimed, so the extracted token is the one a
# reader sees: the alias text for "participant ID as TEXT", the name itself
# for a bare "participant NAME", and the name itself for a participant that
# is never declared but used in a message (Mermaid 11 creates it on first
# use). Declared ids are plumbing, like flowchart node ids, and are skipped.
# The usual _looks_like_file_ref/_looks_like_symbol_ref filter then applies,
# so "as Gmail mailbox" never enters the checked set and "as Operator" is a
# bare word that check() files as advisory.
#
# Mermaid 11.16 (core/assets/MERMAID_VERSION) is the grammar mirrored here:
# "participant"/"actor", optionally after "create", and an optional
# "@{...}" metadata block after the name. Arrows are its ten message
# arrows, optionally followed by a "+"/"-" activation marker. A name that
# itself contains an arrow-shaped run (e.g. "a-xb") splits where Mermaid's
# own lexer would also misread it.
_PARTICIPANT_RE = re.compile(r"^\s*(?:create\s+)?(?:participant|actor)\s+(.+?)\s*$")
_PARTICIPANT_ALIAS_RE = re.compile(r"^(.+?)\s+as\s+(.+)$")
_PARTICIPANT_METADATA_RE = re.compile(r"@\{.*\}$")
_SEQUENCE_ARROW = r"(?:<<-->>|<<->>|-->>|->>|-->|->|--x|-x|--\)|-\))"
_SEQUENCE_MESSAGE_RE = re.compile(r"^\s*(.+?)\s*" + _SEQUENCE_ARROW + r"\s*[+-]?\s*([^:]+?)\s*:")


def _lines_after_frontmatter(fence_body: str) -> list[str]:
    """The lines of a mermaid body after its ``---`` frontmatter block, if any."""
    lines = fence_body.split("\n")
    index = 0
    if lines and lines[0].strip() == "---":
        index = 1
        while index < len(lines) and lines[index].strip() != "---":
            index += 1
        index += 1
    return lines[index:]


def _diagram_type(fence_body: str) -> str:
    """Return the lowercased first keyword of a mermaid body, past frontmatter and comments."""
    for line in _lines_after_frontmatter(fence_body):
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        return stripped.split()[0].lower()
    return ""


def _extract_sequence_participants(fence_body: str) -> list[str]:
    """Return the displayed name of every participant in a sequenceDiagram body."""
    declared_ids: set[str] = set()
    displayed: list[str] = []
    for line in fence_body.split("\n"):
        declaration = _PARTICIPANT_RE.match(line)
        if declaration:
            spec = declaration.group(1)
            alias = _PARTICIPANT_ALIAS_RE.match(spec)
            if alias:
                declared_ids.add(_PARTICIPANT_METADATA_RE.sub("", alias.group(1)).strip())
                displayed.append(alias.group(2).strip().strip('"'))
            else:
                name = _PARTICIPANT_METADATA_RE.sub("", spec).strip()
                declared_ids.add(name)
                displayed.append(name)
            continue
        message = _SEQUENCE_MESSAGE_RE.match(line)
        if message:
            for name in (message.group(1).strip(), message.group(2).strip()):
                if name not in declared_ids:
                    displayed.append(name)
    return displayed


# --- Unlabelled flowchart tokens (audit, 2026-12-22) ------------------------
#
# Mermaid draws an unlabelled node id as the node's text, so in
# "core/fake.py --> pkg.fake_mod" both ids are displayed claims, while
# _MERMAID_LABEL_RE only ever saw bracketed or quoted text. The walker below
# finds the single tokens a flowchart displays without brackets: node ids that
# never receive a label, one-token "|...|" edge labels, and unbracketed subgraph
# titles. It is conservative because a false hard failure is costly: only a
# token with a "/" or "." is kept, multi-word text is never sub-extracted (the
# cookbook's rule that the oracle does not pull a path out of prose), and
# directive statements (style, classDef, click, ...) are skipped whole.
# fmt: off
_FLOWCHART_SKIP_WORDS = frozenset(
    {
        "end", "direction", "classdef", "class", "style", "linkstyle", "click",
        "acctitle", "acctitle:", "accdescr", "accdescr:",
    }
)
# fmt: on
_QUOTED_STRING_RE = re.compile(r'"[^"]*"')
_PIPE_EDGE_LABEL_RE = re.compile(r"\|([^|]*)\|")
_INNERMOST_BRACKET_RE = re.compile(r"\[[^\[\]]*\]|\([^()]*\)|\{[^{}]*\}")
_LABEL_MARKER = "\x00"
# ";" and "&" separate statements and fan-out targets; the rest is a link
# operator: "--", "==", "-.-", "~~~" families, with an optional "<" or "o"/"x"
# head on either end (an "o"/"x" head only when whitespace sets it apart from
# an id that merely ends in that letter).
_FLOWCHART_SPLIT_RE = re.compile(r"[;&]|(?:<|(?<=\s)[ox])?(?:-{2,}|={2,}|-\.+-?|\.+-|~{3,})(?:>|[ox](?=\s|$))?")
_CLASS_SUFFIX_RE = re.compile(r":::\S+")
# Left over from syntax this walker does not model, such as the asymmetric
# shape "A>text]": a token holding one of these is not a bare id.
_NOT_IN_A_BARE_TOKEN = frozenset('[](){}<>|"')


def _flowchart_statements(line: str) -> list[str]:
    """Split one flowchart line on the ";" that end statements.

    A ";" inside a quoted string or a bracketed label is text. Without the
    split, whatever followed "graph LR;" or "style A fill:#fff;" on the same
    line went unread with the header or the directive.
    """
    statements: list[str] = []
    start = depth = 0
    quoted = False
    for index, character in enumerate(line):
        if character == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif character in "[({":
            depth += 1
        elif character in "])}":
            depth = max(depth - 1, 0)
        elif character == ";" and depth == 0:
            statements.append(line[start:index])
            start = index + 1
    statements.append(line[start:])
    return [statement.strip() for statement in statements if statement.strip()]


def _extract_flowchart_bare_tokens(fence_body: str) -> list[str]:
    """Return the single slashed or dotted tokens a flowchart displays unbracketed."""
    candidates: list[str] = []
    labelled: set[str] = set()
    header_seen = False
    for line in _lines_after_frontmatter(fence_body):
        if line.strip().startswith("%%"):
            continue
        for source in _flowchart_statements(line):
            if not header_seen:
                header_seen = True
                continue
            first_word = source.split()[0].lower()
            if first_word in _FLOWCHART_SKIP_WORDS:
                continue
            if first_word == "subgraph":
                title = source[len("subgraph") :].strip()
                # A quoted or bracketed title is label text, already read by
                # _MERMAID_LABEL_RE, and whatever precedes it is an id.
                if title and '"' not in title and "[" not in title:
                    candidates.append(title)
                continue
            statement = _QUOTED_STRING_RE.sub('""', source)
            for edge_label in _PIPE_EDGE_LABEL_RE.findall(statement):
                text = edge_label.strip()
                if text and text != '""':
                    candidates.append(text)
            statement = _PIPE_EDGE_LABEL_RE.sub(" ", statement)
            previous = None
            while previous != statement:
                previous = statement
                statement = _INNERMOST_BRACKET_RE.sub(_LABEL_MARKER, statement)
            for segment in _FLOWCHART_SPLIT_RE.split(statement):
                segment = _CLASS_SUFFIX_RE.sub("", segment.strip())
                if _LABEL_MARKER in segment:
                    labelled.add(segment.split(_LABEL_MARKER, 1)[0].strip().removesuffix("@"))
                elif '""' not in segment:
                    candidates.append(segment)
    # An id that receives a label anywhere displays the label, not the id.
    return [
        token
        for token in candidates
        if token
        and not any(char.isspace() for char in token)
        and ("/" in token or "." in token)
        and _NOT_IN_A_BARE_TOKEN.isdisjoint(token)
        and token not in labelled
    ]
