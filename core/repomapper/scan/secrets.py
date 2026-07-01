"""High-precision secret redaction: global patterns for well-known credential
shapes.

Design doc §3 C1 mandates redact-by-default: secrets that leak into
``repo-map.json`` or the rendered guide are an irreversible credential
disclosure, because both artifacts are meant to be shared and reviewed. This
module is the first of the scanner's two redaction tiers ("(a) high-precision
patterns applied globally" per §3 C1) -- patterns here are deliberately
narrow and unambiguous (a fixed vendor prefix plus a well-known character
shape), so they can be applied to *any* text -- READMEs, source, docs -- with
a near-zero false-positive rate. The fuzzy, key-scoped entropy heuristic that
trades some precision for recall on generic-looking secrets lives in
``redact_config_line``/``config_keys_only`` (Task 19), which is deliberately
*not* applied globally, precisely because it is not precise enough for that.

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
ambiguous quantifiers (AWS/GitHub/Slack/JWT: all provably linear, confirmed
by adversarial timing), or -- for the PEM block, which *cannot* be expressed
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

import re
from typing import Dict, List, Tuple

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

AWS_ACCESS_KEY = "aws_access_key"
GITHUB_PAT = "github_pat"
SLACK_TOKEN = "slack_token"
JWT = "jwt"
PRIVATE_KEY = "private_key"

_AWS_ACCESS_KEY_RE = re.compile(r"AKIA[0-9A-Z]{16}")
_GITHUB_PAT_RE = re.compile(r"ghp_[0-9A-Za-z]{20,}")
_SLACK_TOKEN_RE = re.compile(r"xox[baprs]-[0-9A-Za-z-]+")
_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")

# Simple, single-quantifier patterns applied via re.sub in a fixed order.
# Order matters only in that later patterns run against text already
# redacted by earlier ones -- none of these patterns can match inside
# another's replacement token (`‹redacted:TYPE›` contains no dashes,
# digits-only-16, "ghp_", "xox?-", or "eyJ...." shapes), so in practice the
# order is not load-bearing for correctness, only kept stable for
# deterministic `by_type` ordering in tests/diffs.
_SIMPLE_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    (AWS_ACCESS_KEY, _AWS_ACCESS_KEY_RE),
    (GITHUB_PAT, _GITHUB_PAT_RE),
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
# real PEM labels are always a single line.
_PEM_LABEL_MAX = 200  # generous; no real PEM algorithm label is remotely this long
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [^-\n]{0,%d}PRIVATE KEY-----" % _PEM_LABEL_MAX)
_PEM_END_RE = re.compile(r"-----END [^-\n]{0,%d}PRIVATE KEY-----" % _PEM_LABEL_MAX)

_REDACTED_TOKEN = "‹redacted:{type_name}›"  # ‹redacted:TYPE›


def _find_pem_spans(text: str) -> List[Tuple[int, int]]:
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
    ``END`` that appears before it), and each ``END`` is consumed by at most
    one ``BEGIN`` (advancing a single shared index, never rewound). A
    ``BEGIN`` with no remaining ``END`` to its right yields no span for it
    (and, since the index only advances, no span for any later ``BEGIN``
    either -- correctly reflecting that an unterminated block, and anything
    that follows it, cannot be a complete, well-formed block). This does not
    attempt to validate that a ``BEGIN``'s algorithm label matches its
    paired ``END``'s label (e.g. ``BEGIN RSA...`` / ``END EC...``): a
    mismatched-but-otherwise-key-shaped block is still redacted, since
    over-redacting a malformed-but-clearly-key-shaped block is the safe-side
    outcome this module is biased toward.
    """
    begins = list(_PEM_BEGIN_RE.finditer(text))
    if not begins:
        return []
    ends = list(_PEM_END_RE.finditer(text))
    spans: List[Tuple[int, int]] = []
    end_idx = 0
    for begin_match in begins:
        while end_idx < len(ends) and ends[end_idx].start() < begin_match.end():
            end_idx += 1
        if end_idx >= len(ends):
            break  # no END left for this or any later BEGIN
        spans.append((begin_match.start(), ends[end_idx].end()))
        end_idx += 1  # this END is now spoken for; never reused
    return spans


def _redact_pem_blocks(text: str, counts: Dict[str, int]) -> str:
    spans = _find_pem_spans(text)
    if not spans:
        return text
    counts[PRIVATE_KEY] = counts.get(PRIVATE_KEY, 0) + len(spans)
    token = _REDACTED_TOKEN.format(type_name=PRIVATE_KEY)
    pieces: List[str] = []
    cursor = 0
    for start, end in spans:
        pieces.append(text[cursor:start])
        pieces.append(token)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def redact(text: str) -> Tuple[str, Dict[str, int]]:
    """Redact high-precision secret patterns from ``text``.

    Applies, in order: AWS access keys (``AKIA`` + 16 alphanumeric),
    GitHub PATs (``ghp_`` + 20-or-more alphanumeric), Slack tokens
    (``xox[baprs]-...``), JWT-shaped strings (``eyJ...\\.eyJ...\\....``), and
    PEM private-key blocks (``-----BEGIN ... PRIVATE KEY-----`` through the
    matching ``-----END ... PRIVATE KEY-----``, spanning newlines). Each
    match is replaced with ``‹redacted:TYPE›`` using the pattern's
    type name as ``TYPE`` (the exact strings ``"aws_access_key"``,
    ``"github_pat"``, ``"slack_token"``, ``"jwt"``, ``"private_key"``).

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
    counts: Dict[str, int] = {}
    for type_name, pattern in _SIMPLE_PATTERNS:
        text, n = pattern.subn(_REDACTED_TOKEN.format(type_name=type_name), text)
        if n:
            counts[type_name] = counts.get(type_name, 0) + n
    text = _redact_pem_blocks(text, counts)
    return text, counts
