"""Secret redaction: high-precision global patterns plus key-scoped entropy.

Design doc §3 C1 mandates redact-by-default: secrets that leak into
``repo-map.json`` or the rendered guide are an irreversible credential
disclosure, because both artifacts are meant to be shared and reviewed. This
module implements both of the scanner's redaction tiers (§3 C1):

- **(a) High-precision patterns applied globally** -- :func:`redact`.
  Patterns are deliberately narrow and unambiguous (a fixed vendor prefix
  plus a well-known character shape), so they can be applied to *any* text
  -- READMEs, source, docs -- with a near-zero false-positive rate.
- **(b) The fuzzy high-entropy heuristic, scoped to suspicious keys/files**
  -- :func:`redact_config_line` (line-level, conditional redaction) and
  :func:`config_keys_only` (whole-file, unconditional value discard for
  ``.env*``/key-material files). This tier trades some precision for recall
  on generic-looking secrets that (a)'s exact patterns cannot recognize
  (e.g. an opaque high-entropy string under ``API_SECRET``), which is
  exactly why it is deliberately **not** applied globally the way (a) is --
  doing so would redact every UUID and commit hash in the repo (§3 C1's own
  stated false-positive concern) and make the config summary useless.
- **Orchestration across a file set** -- :func:`scan_and_redact_repo_text`
  routes each file to the right combination of the above by filename (see
  its docstring for the exact routing table and the reasoning for it), and
  aggregates the result into the shape the design doc's schema (§6) expects:
  ``secrets_redacted: {count, by_type}``.

Failure-mode asymmetry: a missed secret here is a security incident (the
value ends up verbatim in a shareable artifact); an over-redacted false
positive is merely annoying. Every choice in this module is biased toward the
former never happening at the cost of occasionally being slightly
over-eager -- but note the patterns below are already precise enough that
false positives from them specifically are effectively impossible (unlike the
entropy heuristic in Task 19, which trades deliberately).

ReDoS hardening (M2 precedent): M2 shipped a real, independently-reproduced
O(n^2) DoS (XML entity-expansion in ``manifests.py``'s pom.xml parser, fixed
in 72120e6). This module is held to the same bar. Every pattern here is
either a fixed-width/simple-character-class match with no nested or
ambiguous quantifiers (AWS/GitHub/Slack: all provably linear, confirmed by
adversarial timing; JWT is linear only because each run has one start, see the
comment above ``_JWT_RE``), or -- for the PEM block, which *cannot* be expressed
this way as a single lazy-dot-star regex without reintroducing exactly M2's
failure shape -- implemented as a two-pass linear scan (see
``_find_pem_spans``) instead of the naive
``-----BEGIN [^-]+PRIVATE KEY-----.*?-----END [^-]+PRIVATE KEY-----`` pattern
applied with ``re.DOTALL`` + ``findall``/``finditer``. That naive form was
measured (during implementation) to scale quadratically: repeated
``-----BEGIN...-----`` occurrences with no matching ``-----END...-----``
anywhere force a full failed lazy scan to end-of-string at *each* BEGIN
position, which is O(n) per attempt and O(n) attempts -- confirmed O(n^2) by
direct measurement (500/1000/2000/3000 repeated fragments scaling
~3.8x/~4x/~2.3x, consistent with quadratic growth), reaching multi-second
times well under the ``fsutil.MAX_READ_BYTES`` (2 MB) cap this scanner
applies to every file read. See ``_find_pem_spans`` for the linear
replacement and ``test_secrets.py``'s "ReDoS / performance hardening"
section for the pinned regression tests.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Union

from .fsutil import MAX_READ_BYTES, is_binary

StrPath = Union[str, "os.PathLike[str]"]

# --- High-precision patterns -------------------------------------------
#
# Each pattern is a fixed literal prefix (a real vendor-specific token
# format) followed by a single, non-nested, bounded-or-simple quantifier
# over an unambiguous character class. None of these can backtrack
# catastrophically: there is exactly one quantifier per pattern, no
# quantifier is nested inside another, and no two adjacent quantifiers
# share an overlapping alphabet in a way that creates ambiguity about where
# one ends and the next begins (the JWT pattern's three segments are
# separated by a literal "." that is itself excluded from the `[\w-]`
# segment alphabet, so each segment's match boundary is unambiguous).
# Unambiguous segments were not enough for JWT: its "eyJ" prefix is made of
# characters its own segment class accepts, so in a run of "eyJ" with no dot
# every "eyJ" was a start that scanned the rest of the run. Measured
# 2026-12-22: 1.28 s at 48 KB, about half an hour at the 2 MB read cap.
# _JWT_RE now gives each run exactly one start.

AWS_ACCESS_KEY = "aws_access_key"
GITHUB_PAT = "github_pat"
GITHUB_TOKEN = "github_token"
GOOGLE_API_KEY = "google_api_key"
OPENAI_API_KEY = "openai_api_key"
ANTHROPIC_API_KEY = "anthropic_api_key"
OPENROUTER_API_KEY = "openrouter_api_key"
HUGGINGFACE_TOKEN = "huggingface_token"
DATABASE_URL = "database_url"
SLACK_TOKEN = "slack_token"
JWT = "jwt"
PRIVATE_KEY = "private_key"

# AKIA is a long-lived key, ASIA a temporary one. ASIA must stand alone, because
# base64 data can hold those letters by chance.
_AWS_ACCESS_KEY_RE = re.compile(r"AKIA[0-9A-Z]{16}|(?<![0-9A-Za-z+/])ASIA[0-9A-Z]{16}(?![0-9A-Za-z+/])")
_GITHUB_PAT_RE = re.compile(r"ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{60,}")
# Since 2026 an installation token (ghs_) can be a JWT of about 520 characters.
# That form comes first, so the whole token goes and _JWT_RE does not count it
# again. Its first two parts are bounded to keep repeated near-matches linear.
_GITHUB_TOKEN_RE = re.compile(r"ghs_eyJ[\w-]{1,200}\.[\w-]{1,2000}\.[\w-]+|gh[ousr]_[0-9A-Za-z]{20,}")
_GOOGLE_API_KEY_RE = re.compile(r"AIza[\w-]{35}")
# The lookbehinds keep words such as "task-proj-..." from matching as "sk-proj-".
# The minimum lengths let placeholders such as "sk-ant-api03-your-key" through.
_OPENAI_API_KEY_RE = re.compile(
    r"(?<![0-9A-Za-z])sk-(?:(?:proj|svcacct|admin)-[\w-]{40,}|[0-9A-Za-z]{20}T3BlbkFJ[0-9A-Za-z]{20})"
)
_ANTHROPIC_API_KEY_RE = re.compile(r"(?<![0-9A-Za-z])sk-ant-[\w-]{40,}")
_OPENROUTER_API_KEY_RE = re.compile(r"(?<![0-9A-Za-z])sk-or-v1-[0-9a-f]{40,}")
_HUGGINGFACE_TOKEN_RE = re.compile(r"(?<![0-9A-Za-z_])hf_[0-9A-Za-z]{34}(?![0-9A-Za-z_])")

# A database URL has no vendor prefix, and documentation is full of examples
# such as postgres://user:password@localhost. So this pattern also judges the
# password: a template, a mask, a stock word or a repeat of the user name is not
# a secret. Only the part up to "@" matches, which keeps the host readable.
_PLACEHOLDER_PASSWORD = (
    r"(?:<[^>@]{0,100}>|\$\{[^}@]{0,100}\}|\$\([^)@]{0,100}\)|\$[A-Z_][A-Z0-9_]{0,100}"
    r"|#?\{{1,2}[^{}@]{0,100}\}{1,2}|%\([^)@]{0,100}\)s|%s|\[[^\]@]{0,100}\]{1,2}|\*{1,100}|\.{1,100}|(?P=user)"
    r"|(?i:x{1,100}|change[_-]?me|tiger|p|(?:(?:your|my|db|database|the|secret)[_-]?){0,3}(?:password|passwd|pass|pwd|pw|secret)))"
)
_DATABASE_URL_RE = re.compile(
    r"(?:postgres(?:ql)?|mysql|mariadb|mssql|mongodb|rediss?|amqps?)(?:\+[a-z0-9]{1,20})?://"
    r"(?P<user>[^\s:/@]{0,100}):(?!" + _PLACEHOLDER_PASSWORD + r"@)[^\s/@\"'`<>]{1,200}@"
)
_SLACK_TOKEN_RE = re.compile(r"xox[baprs]-[0-9A-Za-z-]+")
# One start per run of word characters keeps the pattern linear (see above):
# the left boundary picks the start, and the lookahead drops a run with no
# dotted structure after one pass. A token is often glued to what precedes it
# ("%20" for a space in a URL, the "n" of an escaped newline in JSON), so the
# match may begin before "eyJ" and takes the glued characters with it: showing
# less is the safe side. Measured 2026-12-22 at 2 MB: 0.1 s for a run of "eyJ".
_JWT_RE = re.compile(r"(?<![\w-])(?=[\w-]+\.[\w-]+\.[\w-])[\w-]*?eyJ[\w-]+\.[\w-]+\.[\w-]+")

# Simple, single-quantifier patterns applied via re.sub in a fixed order.
# Order matters only in that later patterns run against text already
# redacted by earlier ones -- none of these patterns can match inside
# another's replacement token (`‹redacted:TYPE›`). Order matters in one place:
# _GITHUB_TOKEN_RE must run before _JWT_RE, because a ghs_ token can contain a
# JWT. Otherwise the order is only kept stable for `by_type` in tests and diffs.
_SIMPLE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (AWS_ACCESS_KEY, _AWS_ACCESS_KEY_RE),
    (GITHUB_PAT, _GITHUB_PAT_RE),
    (GITHUB_TOKEN, _GITHUB_TOKEN_RE),
    (GOOGLE_API_KEY, _GOOGLE_API_KEY_RE),
    (OPENAI_API_KEY, _OPENAI_API_KEY_RE),
    (ANTHROPIC_API_KEY, _ANTHROPIC_API_KEY_RE),
    (OPENROUTER_API_KEY, _OPENROUTER_API_KEY_RE),
    (HUGGINGFACE_TOKEN, _HUGGINGFACE_TOKEN_RE),
    (DATABASE_URL, _DATABASE_URL_RE),
    (SLACK_TOKEN, _SLACK_TOKEN_RE),
    (JWT, _JWT_RE),
]

# PEM private-key block markers, matched independently (see _find_pem_spans)
# rather than as a single DOTALL `.*?`-spanning pattern -- see the module
# docstring for why. Each half is itself a simple, linear, single-quantifier
# pattern: a literal marker, an algorithm label bounded to a single line (no
# stray inclusion of the next block's marker), and the literal "PRIVATE
# KEY-----" close. Restricting the label to `[^-\n]` (not just `[^-]`) also
# guards against a label somehow spanning a newline into unrelated content --
# real PEM labels are always a single line. The optional " BLOCK" admits a PGP
# secret key (``BEGIN PGP PRIVATE KEY BLOCK``), which the bare form missed.
_PEM_LABEL_MAX = 200  # generous; no real PEM algorithm label is remotely this long
_PEM_BEGIN_RE = re.compile(rf"-----BEGIN [^-\n]{{0,{_PEM_LABEL_MAX}}}PRIVATE KEY(?: BLOCK)?-----")
_PEM_END_RE = re.compile(rf"-----END [^-\n]{{0,{_PEM_LABEL_MAX}}}PRIVATE KEY(?: BLOCK)?-----")
# Lines that look like the inside of an armored key, used to bound a BEGIN that
# has no END (see _find_pem_spans). Both are matched with fullmatch on a single
# stripped line and have one unambiguous quantifier each, so they are linear.
# Base64 body: 16+ characters so a short word or number never counts as key text.
_PEM_BODY_LINE_RE = re.compile(r"[A-Za-z0-9+/=]{16,}")
# Armor header: PEM Proc-Type:/DEK-Info:, PGP Version:/Comment:.
_PEM_HEADER_LINE_RE = re.compile(r"[A-Za-z0-9-]+: .+")
# What a quoted or commented excerpt puts before each line: a Markdown quote, a
# comment marker, an opening quote. Each alternative starts with a different
# character, so the repetition is linear.
_PEM_LINE_PREFIX_RE = re.compile(r"(?:[>#*\"'\s]|//)+")
# A key held on one line, as JSON and .env files hold it: the marker, then each
# body line after a written-out "\n" or "\r\n". The backslash is not a base64
# character, so each repeat has one way to match.
_PEM_ESCAPED_BODY_RE = re.compile(r"(?:(?:\\r)?\\n[A-Za-z0-9+/=]{16,})+")

_REDACTED_TOKEN = "‹redacted:{type_name}›"  # ‹redacted:TYPE›


def _find_pem_spans(text: str) -> list[tuple[int, int]]:
    """Find ``(start, end)`` spans of PEM private-key blocks in ``text``.

    Deliberately *not* a single ``-----BEGIN...-----.*?-----END...-----``
    regex with ``re.DOTALL`` (see the module docstring for the measured
    O(n^2) blowup that shape causes on adversarial input). Instead: find
    every ``BEGIN`` marker and every ``END`` marker independently (each a
    single linear regex pass, O(n) total, no backtracking hazard since
    neither has a DOTALL-spanning quantifier), then pair them up with one
    forward sweep over both sorted-by-position lists -- also O(n) total,
    since each list is consumed in order and never re-scanned.

    Pairing rule: each ``BEGIN`` claims the *next* ``END`` that starts at or
    after that ``BEGIN``'s own end (so a ``BEGIN`` can never "pair" with an
    ``END`` that appears before it), provided no other ``BEGIN`` comes first,
    and each ``END`` is consumed by at most one ``BEGIN`` (advancing a single
    shared index, never rewound). A paired block spans ``BEGIN`` through
    ``END``. This does not attempt to validate that a ``BEGIN``'s algorithm
    label matches its paired ``END``'s label (e.g. ``BEGIN RSA...`` /
    ``END EC...``): a mismatched-but-otherwise-key-shaped block is still
    redacted, since over-redacting a malformed-but-clearly-key-shaped block is
    the safe-side outcome this module is biased toward.

    A ``BEGIN`` with no ``END`` before the next ``BEGIN`` (or none at all) is
    what a README or guide shows when it quotes the start of a key, so it is
    still reported when key material follows it: the span runs from the
    marker through the last base64 line of the run of key-shaped lines after
    it (see :func:`_walk_unterminated_pem`). A ``BEGIN`` with nothing
    key-shaped after it -- text that merely mentions the marker, or a marker
    followed by prose -- yields no span. Each walk stops at the first line
    that does not look like key text and never goes past the next ``BEGIN``,
    so no line is walked from two starting points, the whole scan stays O(n),
    and every ``BEGIN`` is judged on its own: a bare marker cannot hide a
    complete key that follows it.

    While an ``END`` is still ahead, such a ``BEGIN`` is treated less
    strictly. Until 2026-12-22 it paired with that ``END`` and everything
    between was redacted, so coverage here must not be weaker: its span runs
    through the last run of 16 or more base64 characters before the next
    ``BEGIN``, whatever surrounds that run. Prose with no such run is still
    left alone.
    """
    begins = list(_PEM_BEGIN_RE.finditer(text))
    if not begins:
        return []
    ends = list(_PEM_END_RE.finditer(text))
    spans: list[tuple[int, int]] = []
    end_idx = 0
    for i, begin_match in enumerate(begins):
        while end_idx < len(ends) and ends[end_idx].start() < begin_match.end():
            end_idx += 1
        next_begin = begins[i + 1].start() if i + 1 < len(begins) else len(text)
        if end_idx < len(ends) and ends[end_idx].start() < next_begin:
            spans.append((begin_match.start(), ends[end_idx].end()))
            end_idx += 1  # this END is now spoken for; never reused
            continue
        span_end = _walk_unterminated_pem(text, begin_match.end(), next_begin)
        if end_idx < len(ends):
            search_from = begin_match.end() if span_end is None else span_end
            for run in _PEM_BODY_LINE_RE.finditer(text, search_from, next_begin):
                span_end = run.end()
        if span_end is not None:
            spans.append((begin_match.start(), span_end))
    return spans


def _walk_unterminated_pem(text: str, marker_end: int, limit: int) -> int | None:
    """Bound the key text after a ``BEGIN`` marker that has no ``END``.

    ``limit`` is where the next ``BEGIN`` starts (or the end of the text); the
    walk reads nothing at or past it, so that marker gets its own verdict.

    Walks the lines after the marker's line while each one looks like the
    inside of an armored key: a base64 line (``_PEM_BODY_LINE_RE``), an armor
    header (``_PEM_HEADER_LINE_RE``), or an empty line directly after the
    marker line or a header (PGP puts a blank line after its headers). What a
    quote or a comment puts before a line (``_PEM_LINE_PREFIX_RE``) is set
    aside first. A key held on one line, with its line breaks written out
    after the marker (``_PEM_ESCAPED_BODY_RE``), is bounded on that line.

    Returns the end of the last base64 line in the run, or ``None`` when the
    run holds no base64 line, so a header-like line such as ``Note: see
    below`` never counts as a key by itself and trailing header-like lines are
    not redacted. A short final base64 line (a
    PEM body's last line, a PGP ``=XXXX`` checksum) stops the walk and is
    left in place: the excerpt is redacted, not a complete key.
    """
    escaped_body = _PEM_ESCAPED_BODY_RE.match(text, marker_end, limit)
    if escaped_body is not None:
        return escaped_body.end()
    newline = text.find("\n", marker_end, limit)
    if newline == -1:
        return None
    pos = newline + 1
    span_end: int | None = None
    blank_counts = True  # directly after the marker line
    while pos < limit:
        newline = text.find("\n", pos, limit)
        line_end = limit if newline == -1 else newline
        line = text[pos:line_end].strip()
        prefix = _PEM_LINE_PREFIX_RE.match(line)
        if prefix is not None:
            line = line[prefix.end() :]
        if not line:
            if not blank_counts:
                break
            blank_counts = False
        elif _PEM_BODY_LINE_RE.fullmatch(line):
            span_end = line_end
            blank_counts = False
        elif _PEM_HEADER_LINE_RE.fullmatch(line):
            blank_counts = True
        else:
            break
        pos = line_end + 1
    return span_end


def _redact_pem_blocks(text: str, counts: dict[str, int]) -> str:
    spans = _find_pem_spans(text)
    if not spans:
        return text
    counts[PRIVATE_KEY] = counts.get(PRIVATE_KEY, 0) + len(spans)
    token = _REDACTED_TOKEN.format(type_name=PRIVATE_KEY)
    pieces: list[str] = []
    cursor = 0
    for start, end in spans:
        pieces.append(text[cursor:start])
        pieces.append(token)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def redact(text: str) -> tuple[str, dict[str, int]]:
    """Redact high-precision secret patterns from ``text``.

    Applies every pattern in ``_SIMPLE_PATTERNS``, in order: vendor tokens
    (AWS, GitHub, Google, OpenAI, Anthropic, OpenRouter, Hugging Face, Slack),
    database URLs that contain a password, and JWT-shaped strings
    (``eyJ...\\.eyJ...\\....``). Then it applies
    PEM private-key blocks (``-----BEGIN ... PRIVATE KEY-----`` through the
    matching ``-----END ... PRIVATE KEY-----``, spanning newlines; with no
    ``END``, through the last line of key text after the marker). Each
    match is replaced with ``‹redacted:TYPE›`` using the pattern's
    type name as ``TYPE``: the constants defined above, such as
    ``"aws_access_key"`` or ``"private_key"``.

    Safe to call on arbitrary text: never raises regardless of how
    malformed, binary-derived (e.g. containing the Unicode replacement
    character or control bytes), or adversarial the input is, and every
    pattern is either provably linear by construction (no nested/ambiguous
    quantifiers) or, for the PEM block, implemented as an explicitly linear
    two-pass scan rather than a backtracking-prone single regex (see
    ``_find_pem_spans`` and the module docstring for the measured DoS this
    avoids). Ordinary text containing none of these shapes is returned
    completely unchanged -- these patterns are precise enough that they do
    not fire on commit hashes, UUIDs, or other incidental-looking strings.

    Args:
        text: Arbitrary text to scan. Never mutated in place (a new string
            is returned); the caller decides what to do with the original.

    Returns:
        ``(redacted_text, counts_by_type)``. ``counts_by_type`` only
        contains keys for patterns that matched at least once (an ordinary
        string with no secrets yields ``{}``, not a dict of zeros).
    """
    counts: dict[str, int] = {}
    for type_name, pattern in _SIMPLE_PATTERNS:
        text, n = pattern.subn(_REDACTED_TOKEN.format(type_name=type_name), text)
        if n:
            counts[type_name] = counts.get(type_name, 0) + n
    text = _redact_pem_blocks(text, counts)
    return text, counts


def find_secrets(text: str) -> list[tuple[int, str]]:
    """Locate what :func:`redact` would replace, as ``(line, type)`` pairs.

    Lines count from 1 and the list is sorted. The matched text is left out on
    purpose: callers print these results, and a report must not repeat a secret.
    """
    spans = [(*m.span(), type_name) for type_name, pattern in _SIMPLE_PATTERNS for m in pattern.finditer(text)]
    spans += [(start, end, PRIVATE_KEY) for start, end in _find_pem_spans(text)]
    found: list[tuple[int, str]] = []
    line, cursor, covered = 1, 0, 0
    # One forward pass, so a text full of matches does not cost a full recount each.
    for start, end, type_name in sorted(spans):
        if start < covered:
            continue  # part of the match before it, such as the JWT in a ghs_ token
        covered = end
        line += text.count("\n", cursor, start)
        cursor = start
        found.append((line, type_name))
    return found


# --- Key-scoped entropy heuristic (tier b) ----------------------------------
#
# This tier exists because tier (a)'s exact patterns cannot recognize a
# generic-looking secret with no distinctive vendor prefix -- an opaque
# random string assigned to `API_SECRET` in a config file looks, byte for
# byte, like any other string unless you also look at *where* it is (the key
# name) or *how random* it is (its entropy). Both signals are individually
# weak (a suspicious key name alone proves nothing about the value; a
# high-entropy value alone is indistinguishable from a UUID or commit hash),
# so they are combined: only a suspicious key name is allowed to trigger the
# entropy/length check at all, and only a value that also looks random or
# long enough is actually redacted. This keeps a benign key's value (a UUID,
# a commit hash, a build number) intact even though its raw length or
# entropy might otherwise cross the same threshold -- see
# ``test_shannon_entropy_uuid_below_threshold`` /
# ``test_benign_key_uuid_value_preserved`` for the concrete worked example
# from the design doc.

ENTROPY = "entropy"

# Key names considered "suspicious enough that its value deserves scrutiny."
# Matched case-insensitively, as a substring (not an anchored full-key
# match), since real-world config keys embed these words inside longer names
# (`STRIPE_API_SECRET`, `dbPasswordHash`, `OAUTH_CLIENT_SECRET`) as often as
# they equal them outright.
#
# `key` alone is deliberately NOT a bare-substring match (unlike the other
# words here) -- post-M4-review testing found it matches essentially every
# `*_key` field name that has nothing to do with secret material (`cache_key`,
# `sort_key`, `s3_object_key`, `primary_key`, `partition_key`,
# `idempotency_key`, `foreign_key`, `map_key`, even `keyword`), a 100%
# false-positive rate on that sample. `key` only counts when paired with a
# secret-qualifying word (`api_key`, `secret_key`, `private_key`,
# `encryption_key`, `access_key`, `auth_key`, `signing_key`, `session_key`,
# `master_key`) or when it IS the entire key name (`KEY=...`).
# The run after `encrypt` is bounded: unbounded, a key made of repeated
# "encrypt" was rescanned from each one, 2.75 s at 56 KB (2026-12-22).
SUSPICIOUS_KEY_PATTERN = re.compile(
    r"secret|token|pwd|password|passwd|credential"
    r"|(?:api|private|access|auth|encrypt\w{0,64}|signing|session|master)[_-]?key"
    r"|^key$",
    re.IGNORECASE,
)

# Minimum value length, independent of entropy, that alone is enough to
# treat a suspicious key's value as secret-shaped (per task spec: `len(value)
# >= 20 OR entropy >= 4.0`). A short suspicious-keyed value (`API_KEY=abc`)
# is left alone -- the key name alone is not sufficient evidence; the value
# also has to look like it could plausibly be a real credential.
_MIN_SUSPICIOUS_VALUE_LEN = 20

# Shannon-entropy threshold (bits per character) above which a value is
# treated as "looks random enough to be a generated secret," independent of
# length. 4.0 sits between typical structured/hex-ish identifiers (a UUID's
# hex+dash alphabet measures ~3.4 bits/char, comfortably below this) and
# typical generated secrets (mixed-case alphanumeric API keys commonly land
# in the 4.5-6.0 bits/char range) -- this is the literal threshold specified
# in the design doc / implementation plan (§3 C1, Task 19), which already
# reflects a considered choice between false-positive and false-negative
# rates for this exact use case; not re-derived here.
_ENTROPY_THRESHOLD = 4.0

# A KEY=VALUE or KEY: VALUE -shaped line. Deliberately permissive about the
# key (allows the common `export KEY=...` shell/`.env` convention by not
# anchoring the key to the start of the match, only requiring it be the last
# whitespace-delimited token before the separator) and splits on the FIRST
# '=' or ':' only, so a value that itself contains either character (e.g.
# base64 padding "==", or a URL value with a scheme colon) is captured
# whole rather than truncated. A line is only recognized as KEY=VALUE-shaped
# at all if it does not start with '#' (comments are never parsed as
# assignments, regardless of what they contain) and the key portion looks
# like a real identifier (letters/digits/underscore/dash only) -- this is
# what excludes ordinary prose ("just some text: more text") and code
# ("def foo():") from being misparsed as a config line.
_COMMENT_LINE_RE = re.compile(r"^\s*#")
_KEY_VALUE_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z0-9_.-]+)\s*[:=]\s*(.*)$")


def shannon_entropy(s: str) -> float:
    """Return the Shannon entropy of ``s``, in bits per character.

    Standard formula: ``-sum(p * log2(p) for p in symbol_frequencies)``,
    where ``p`` is each distinct character's relative frequency in ``s``.
    Returns ``0.0`` for an empty string (rather than raising on
    ``log2(0)``) and for any string made of a single repeated character
    (zero uncertainty either way).
    """
    if not s:
        return 0.0
    length = len(s)
    counts = Counter(s)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def _strip_matching_quotes(value: str) -> str:
    """Strip one layer of matching single/double quotes around ``value``.

    ``.env``/YAML/ini-style files near-universally allow (and often require,
    for values containing spaces) wrapping a value in quotes -- e.g.
    ``API_SECRET="Zx9p..."``. Stripping them before the length/entropy check
    measures the actual secret's characteristics rather than the syntactic
    wrapper's, which is the more correct interpretation of "the value" in
    either direction (a wrapped short value should not be padded past the
    length threshold by its quotes; a wrapped long value should not be
    shorted below it either). Only a single matching pair is stripped (not
    repeatedly), and only when both the leading and trailing character are
    present and match -- an unbalanced or absent quote is left as-is.
    """
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_key_value_line(line: str) -> tuple[str, str] | None:
    """Parse a ``KEY=VALUE``/``KEY: VALUE``-shaped line into ``(key, value)``.

    Returns ``None`` for anything that is not recognizably a single
    assignment: comments (``#``-prefixed), blank/whitespace-only lines, and
    lines with no ``=``/``:`` separator at all (ordinary prose, code, etc.).
    The returned ``value`` has one layer of surrounding quotes stripped (see
    ``_strip_matching_quotes``) but is otherwise exactly what followed the
    first separator, untrimmed of anything else.
    """
    if _COMMENT_LINE_RE.match(line) or not line.strip():
        return None
    match = _KEY_VALUE_LINE_RE.match(line)
    if not match:
        return None
    key, value = match.group(1), match.group(2)
    return key, _strip_matching_quotes(value.strip())


def _looks_secret_shaped(value: str) -> bool:
    return len(value) >= _MIN_SUSPICIOUS_VALUE_LEN or shannon_entropy(value) >= _ENTROPY_THRESHOLD


def redact_config_line(line: str) -> tuple[str, dict[str, int]]:
    """Redact ``line`` if it is a suspicious-key assignment with a
    secret-shaped value.

    Parses ``line`` as ``KEY=VALUE`` or ``KEY: VALUE`` (see
    ``_parse_key_value_line`` for the exact grammar, including the
    ``export KEY=...`` convention). If parsing fails (the line is a
    comment, blank, or not assignment-shaped at all), ``line`` is returned
    completely unchanged with an empty counts dict -- this function never
    guesses at content it cannot confidently parse as a single assignment.

    When the line does parse, the value is redacted (replaced with
    ``‹redacted:entropy›``, appended after the key/separator exactly as
    written) **only if both**:

    1. The key matches :data:`SUSPICIOUS_KEY_PATTERN` (contains
       ``secret``/``token``/``pwd``/``password``/``passwd``/``credential``,
       or ``key`` paired with a secret-qualifying word such as
       ``api_key``/``secret_key``/``encryption_key``, or is the bare key
       ``KEY``, case-insensitively), **and**
    2. The value looks secret-shaped: ``len(value) >= 20`` **or**
       :func:`shannon_entropy` ``(value) >= 4.0``.

    Both conditions are required. A suspicious key with a short,
    low-entropy value (``API_KEY=abc``) is left alone -- the key name alone
    is not sufficient evidence. Symmetrically, and this is the load-bearing
    false-positive guard: a **non-suspicious** key's value is *never*
    touched regardless of its length or entropy -- a UUID or commit hash
    under a benign key (``commit=550e8400-...``) survives completely
    unchanged, because condition 1 alone already fails for it, so condition
    2 is never even evaluated. Lines that are not ``KEY=VALUE``-shaped at
    all pass through completely untouched.
    """
    parsed = _parse_key_value_line(line)
    if parsed is None:
        return line, {}
    key, value = parsed
    if not SUSPICIOUS_KEY_PATTERN.search(key):
        return line, {}
    if not _looks_secret_shaped(value):
        return line, {}
    separator_match = re.search(r"[:=]", line)
    prefix = line[: separator_match.end()] if separator_match else line
    return f"{prefix} {_REDACTED_TOKEN.format(type_name=ENTROPY)}", {ENTROPY: 1}


# Bucket name for a whole-value discard from a sensitive file. Deliberately
# NOT ``ENTROPY``: no entropy was measured for these -- the value was dropped
# because of the filename alone, unconditionally. Sharing the bucket made the
# entropy count mean "entropy redactions plus every value in every .env",
# which reliably misread as "this repo is full of high-entropy secrets" (a
# real 142-file scan reported 12 under "entropy" of which 11 were .env
# discards, and the guide had to spend a paragraph explaining the field name).
SENSITIVE_FILE = "sensitive_file"

# --- Sensitive-file keys-only extraction ------------------------------------
#
# Per design §3 C1: "Never read value-bodies of .env*, *.pem/.key/.p12/.pfx,
# id_rsa*, *.keystore; record key names only." This is a stronger guarantee
# than redact_config_line's conditional redaction -- for these specific
# file-type patterns, EVERY value is discarded unconditionally (not even
# entropy-checked), because a file that is *itself* a secret-material file
# (an actual private key, an actual .env) is not a place where "some values
# are safe to keep" is a defensible default; the safe default is "no values
# from this file ever appear in an artifact, full stop."

# Each pattern carries the kind that ``config_files[].kind`` reports for it, so
# what counts as a sensitive file and what it is called are one table. The
# first match names the kind: ``id_rsa.key`` is an ssh key, not a ``*.key``.
_SENSITIVE_FILE_KINDS: list[tuple[str, re.Pattern[str]]] = [
    ("env", re.compile(r"^\.env(\..*)?$", re.IGNORECASE)),  # .env, .env.local, .env.production, ...
    ("pem", re.compile(r".*\.pem$", re.IGNORECASE)),
    ("ssh_key", re.compile(r"^id_rsa(\..*)?$", re.IGNORECASE)),  # id_rsa, id_rsa.pub
    ("key", re.compile(r".*\.key$", re.IGNORECASE)),
    ("keystore", re.compile(r".*\.keystore$", re.IGNORECASE)),
    ("keystore", re.compile(r".*\.p12$", re.IGNORECASE)),
    ("keystore", re.compile(r".*\.pfx$", re.IGNORECASE)),
]


def sensitive_file_kind(relpath: str) -> str | None:
    """The kind of sensitive file ``relpath`` is named as, or ``None`` if it is not one."""
    name = Path(relpath).name
    return next((kind for kind, pattern in _SENSITIVE_FILE_KINDS if pattern.match(name)), None)


def config_keys_only(relpath: str, text: str) -> list[str]:
    """Return only the key names from ``text``, for sensitive-file types.

    Applies to files matching the patterns design §3 C1 calls out by name:
    ``.env`` and its variants (``.env.local``, ``.env.production``, ...),
    ``*.pem``, ``*.key``, ``id_rsa``/``id_rsa.pub`` (and other
    ``id_rsa.*`` variants), ``*.keystore``, ``*.p12``, ``*.pfx`` -- matched
    against ``relpath``'s basename, case-insensitively. For any other
    filename, this function is not the applicable guard (whole-file secret
    scanning for those goes through ``redact``/``redact_config_line``
    instead) and it returns ``[]`` without inspecting ``text`` at all.

    For a recognized sensitive file, every line is parsed the same way as
    ``redact_config_line`` (``KEY=VALUE``/``KEY: VALUE``, ``#`` comments and
    blank lines skipped, ``export KEY=...`` recognized) but **unconditionally
    discards the value** for every line, regardless of the key's name or the
    value's length/entropy -- this is deliberately not gated the way
    ``redact_config_line`` is, per §3 C1's "never read value-bodies" for
    these specific file types. Keys are returned in file order (not sorted)
    since this is meant to read as "the keys as they appear in the file,"
    matching how a human would skim a ``.env`` file's shape; determinism
    still holds because the input file's line order is itself fixed.
    """
    if sensitive_file_kind(relpath) is None:
        return []
    keys: list[str] = []
    # The quote character of a value that opened on an earlier line and has
    # not closed yet. Lines up to the one that closes it are the value's own
    # text, whatever they look like, and are never read as assignments. An
    # unclosed quote hides the rest of the file: fewer keys, never a value.
    open_quote = ""
    for line in text.splitlines():
        if open_quote:
            if open_quote in line:
                open_quote = ""
            continue
        parsed = _parse_key_value_line(line)
        if parsed is None:
            continue
        key, value = parsed
        # _parse_key_value_line has removed a matching pair, so a value that
        # still starts with a quote and holds no second one runs on.
        if value[:1] in ('"', "'") and value.count(value[0]) == 1:
            open_quote = value[0]
        if not _looks_like_padded_base64(key, value):
            keys.append(key)
    return keys


def _looks_like_padded_base64(key: str, value: str) -> bool:
    """Whether a parsed line is really a line of key material, not a key.

    Base64 uses "=" only as trailing padding, so a base64 line ending in
    padding parses as a key with nothing (or only more "=") after it. Real
    empty assignments (``DEBUG=``, ``NEXT_PUBLIC_API_URL=`` in a
    .env.example) are conventionally single-case, so only a mixed-case key is
    refused. Accepted residual: a single-case base64 line still passes, with
    probability about 2*(36/62)^L for an L-character line (under 0.01 percent
    at 20 characters; a 4-character tail passes about 23 percent of the time
    and discloses at most 3 bytes).
    """
    # What can follow the padding on the last line of a quoted multi-line
    # value: its closing quote, and the comma, semicolon or backslash a JSON,
    # shell or properties file puts after it.
    if value.strip("=\"'`,;\\ \t"):
        return False
    has_upper = any("A" <= character <= "Z" for character in key)
    has_lower = any("a" <= character <= "z" for character in key)
    return has_upper and has_lower


# --- Orchestration: redaction enforced at every artifact boundary ----------
#
# Task 20 (design §3 C1's "write/share gate"): nothing that could contain a
# secret is allowed to flow into any artifact without passing through one of
# the functions above first. This is the thin wiring layer that decides,
# per file, *which* combination applies -- the routing choice itself is the
# security-relevant decision here (the individual redaction functions were
# already covered by Tasks 18-19), so it is spelled out explicitly rather
# than left implicit in a generic file loop.
#
# Routing (checked in this order, first match wins):
#
#   1. Sensitive filename (config_keys_only's own patterns: .env*, *.pem,
#      *.key, id_rsa*, *.keystore, *.p12, *.pfx) -> config_keys_only ONLY.
#      This is the strongest available guarantee (whole-value discard,
#      never entropy-gated) and it must be checked FIRST, before the file's
#      raw content is handed to anything else: a real private-key file or
#      .env must never have its actual body passed to redact()/
#      redact_config_line, even transiently, even if doing so would
#      *probably* still redact whatever those functions recognize. "Never
#      read value-bodies" (§3 C1) is a stronger, simpler-to-audit promise
#      than "read them but always redact what we find" -- fewer code paths
#      ever see the plaintext at all.
#   2. Config-like extension (.ini, .cfg, .yaml, .yml, .toml, .json --
#      chosen as "files whose grammar is fundamentally KEY=VALUE or
#      KEY: VALUE pairs, where the entropy heuristic's key-name signal is
#      directly applicable") -> BOTH redact_config_line per line AND the
#      global redact() over the whole file. Deliberately layered rather
#      than line-level-only: redact_config_line's KEY=VALUE grammar does
#      not recognize JSON's quoted keys (`"API_SECRET": "..."`) or values
#      nested inside YAML/TOML structures beyond one level, so relying on
#      it alone would silently miss a high-precision-pattern secret (e.g.
#      an AWS key) embedded in exactly those shapes -- confirmed by testing
#      before writing this: a quoted-key line like
#      `"API_SECRET": "Zx9p..."` does not match the KEY=VALUE regex and
#      passes through redact_config_line completely untouched. The global
#      pass is what still catches it. Running both is strictly safer than
#      either alone and the cost is negligible (a handful of extra regex
#      passes per config file).
#   3. Everything else (source, docs, READMEs, unrecognized extensions) ->
#      global redact() only. This is what catches a stray secret pasted
#      into a README code block or hardcoded in source -- the scenario the
#      Task 20 test brief itself uses as its worked example.
#
# Binary and unreadable files contribute nothing (skip, don't crash) -- the
# same "expected messiness" posture as every other content reader in this
# scanner (fsutil's guards are reused here, not re-implemented).

_CONFIG_LIKE_EXTENSIONS = frozenset({"ini", "cfg", "yaml", "yml", "toml", "json"})


def _is_config_like_filename(relpath: str) -> bool:
    suffix = Path(relpath).suffix  # includes leading dot, empty if none
    return bool(suffix) and suffix[1:].lower() in _CONFIG_LIKE_EXTENSIONS


def _read_text_guarded(root: Path, relpath: str) -> str | None:
    """Read ``relpath``'s text via the shared binary/size guards.

    Mirrors ``imports_py._read_source_guarded`` / ``stubs._read_text_guarded``:
    returns ``None`` (never raises) for binary, missing, or otherwise
    unreadable files. One leading byte order mark is dropped: Windows editors
    write it, and left in place it glues itself to the first line, so a
    ``.env``'s first key went unreported.
    """
    abs_path = root / relpath
    if is_binary(abs_path):
        return None
    try:
        with open(abs_path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES)
    except OSError:
        return None
    return raw.decode("utf-8", "replace").removeprefix("\ufeff")


def _merge_counts(total: dict[str, int], addition: dict[str, int]) -> None:
    for type_name, n in addition.items():
        total[type_name] = total.get(type_name, 0) + n


def scan_and_redact_repo_text(root: StrPath, files: list[str]) -> dict[str, Any]:
    """Apply the full redaction pipeline across ``files`` and aggregate results.

    This is the Task 20 "every artifact boundary" wiring: for each file in
    ``files``, routes its content through the appropriate combination of
    :func:`config_keys_only`, :func:`redact_config_line`, and :func:`redact`
    based on the filename (see the section comment above this function for
    the exact routing table and rationale), so that nothing entering
    ``repo-map.json`` or the rendered guide can carry a secret value that
    any of those functions would have caught.

    Args:
        root: Repository root that ``files`` are relative to.
        files: POSIX, root-relative file paths (as from
            :func:`repomapper.scan.inventory.list_files`).

    Returns:
        A dict with two keys, matching the design doc's schema (§6) field
        names:

        - ``"secrets_redacted"``: ``{"count": int, "by_type": {type: int}}``
          -- aggregated across every file and every redaction function that
          ran: the global pattern redactor (one bucket per vendor pattern),
          the per-line entropy redactor (``"entropy"``), and the
          sensitive-file keys-only extractor (``"sensitive_file"``, one per
          discarded value -- a discarded value is still a redaction event
          for accounting purposes even though ``config_keys_only`` never
          constructs a ``‹redacted:...›`` replacement string for it). The
          two heuristic buckets are kept separate so ``"entropy"`` counts
          only values an entropy measurement actually judged.
        - ``"config_files"``: ``{relpath: [key, ...]}`` -- for every
          sensitive file (matched via :func:`config_keys_only`'s own
          filename patterns) that yielded at least one recognized
          ``KEY=VALUE`` line, its extracted key names. Files with no
          recognized key/value lines (or that are not sensitive filenames
          at all) do not appear as keys in this dict.

        Binary, missing, or otherwise unreadable files contribute nothing
        to either field and never raise -- consistent with every other
        content reader in this scanner.
    """
    root_path = Path(root)
    total_counts: dict[str, int] = {}
    config_files: dict[str, list[str]] = {}

    for relpath in files:
        text = _read_text_guarded(root_path, relpath)
        if text is None:
            continue

        if sensitive_file_kind(relpath) is not None:
            keys = config_keys_only(relpath, text)
            if keys:
                config_files[relpath] = keys
                # A discarded value is a redaction event even though
                # config_keys_only never builds a replacement token for it,
                # so it is counted -- under its own SENSITIVE_FILE type,
                # because the decision that discarded it was "this filename
                # is key material", not the entropy heuristic. The aggregate
                # count still reflects every value this pipeline kept out of
                # the artifact; only the attribution is now accurate.
                total_counts[SENSITIVE_FILE] = total_counts.get(SENSITIVE_FILE, 0) + len(keys)
            continue

        if _is_config_like_filename(relpath):
            redacted_lines = []
            for line in text.splitlines():
                redacted_line, line_counts = redact_config_line(line)
                redacted_lines.append(redacted_line)
                _merge_counts(total_counts, line_counts)
            text = "\n".join(redacted_lines)

        _, global_counts = redact(text)
        _merge_counts(total_counts, global_counts)

    return {
        "secrets_redacted": {
            "count": sum(total_counts.values()),
            "by_type": total_counts,
        },
        "config_files": config_files,
    }
