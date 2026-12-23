import base64
import time

import pytest
from repomapper.scan.secrets import find_secrets, redact


def test_aws_access_key_redacted_and_counted():
    text = "config: AKIAIOSFODNN7EXAMPLE end"
    redacted, counts = redact(text)
    assert "AKIA" not in redacted
    assert counts["aws_access_key"] == 1
    assert "‹redacted:aws_access_key›" in redacted


def test_github_pat_redacted_and_counted():
    text = "token=ghp_16C7e42F292c6912E7710c838347Ae178B4a"
    redacted, counts = redact(text)
    assert "ghp_" not in redacted
    assert counts["github_pat"] >= 1


def test_slack_token_redacted_and_counted():
    text = "SLACK_TOKEN=xoxb-123456789012-123456789012-abcdefGHIJKLmnopqrstuvwx"
    redacted, counts = redact(text)
    assert "xoxb-" not in redacted
    assert counts["slack_token"] == 1


def test_slack_token_all_recognized_prefixes():
    for prefix in ("xoxb", "xoxa", "xoxp", "xoxr", "xoxs"):
        text = f"{prefix}-111-222-abcdefghijklmnop"
        redacted, counts = redact(text)
        assert f"{prefix}-" not in redacted
        assert counts.get("slack_token") == 1


def test_jwt_redacted_and_counted():
    text = (
        "Authorization: Bearer "
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    redacted, counts = redact(text)
    assert "eyJ" not in redacted
    assert counts["jwt"] == 1


def test_pem_block_redacted_dotall():
    text = "-----BEGIN RSA PRIVATE KEY-----\nabc\ndef\n-----END RSA PRIVATE KEY-----"
    redacted, counts = redact(text)
    assert "PRIVATE KEY" not in redacted
    assert "abc" not in redacted
    assert counts["private_key"] == 1


def test_pem_block_generic_and_ec_variants():
    for label in ("RSA ", "EC ", ""):
        text = f"-----BEGIN {label}PRIVATE KEY-----\nbody\n-----END {label}PRIVATE KEY-----"
        redacted, counts = redact(text)
        assert "PRIVATE KEY" not in redacted
        assert counts["private_key"] == 1


def test_pem_block_multiline_body_fully_removed():
    body = "\n".join(f"line{i}line{i}line{i}line{i}" for i in range(20))
    text = f"-----BEGIN RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----"
    redacted, counts = redact(text)
    assert "line0" not in redacted
    assert "line19" not in redacted
    assert counts["private_key"] == 1


def test_multiple_pem_blocks_both_redacted():
    block = "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"
    text = f"first {block} middle {block} last"
    redacted, counts = redact(text)
    assert redacted.count("abc") == 0
    assert counts["private_key"] == 2


def test_precise_patterns_combined():
    """Task-brief style combined case: three distinct secret shapes in one
    string, each redacted and separately counted."""
    s = "AKIAIOSFODNN7EXAMPLE and ghp_16C7e42F292c69ABCDEFGHIJKLM and eyJhbGciOi.eyJzdWIiOi.J-K_9"
    red, counts = redact(s)
    assert "AKIA" not in red and "ghp_" not in red
    assert counts["aws_access_key"] == 1
    assert counts["github_pat"] >= 1


def test_no_false_positives_on_ordinary_text():
    text = (
        "This module handles user authentication and reads configuration "
        "from environment variables. The commit hash is a1b2c3d4e5f6 and "
        "the UUID is 550e8400-e29b-41d4-a716-446655440000. See README.md "
        "for setup instructions. def foo(key, token): return key + token"
    )
    redacted, counts = redact(text)
    assert redacted == text
    assert counts == {}


def test_empty_string_returns_unchanged():
    redacted, counts = redact("")
    assert redacted == ""
    assert counts == {}


def test_redact_never_raises_on_malformed_binaryish_input():
    """redact() must be safe to call on arbitrary text, including strings
    decoded from binary content with the replacement character, control
    characters, and other non-source-code noise."""
    weird = "��\x00\x01-----BEGIN� garbage \x07 AKIA �" * 50
    redacted, counts = redact(weird)  # must not raise
    assert isinstance(redacted, str)
    assert isinstance(counts, dict)


def test_redact_does_not_mutate_unrelated_content():
    text = "before-text AKIAIOSFODNN7EXAMPLE after-text unrelated=value123"
    redacted, _ = redact(text)
    assert redacted.startswith("before-text ")
    assert redacted.endswith(" after-text unrelated=value123")


# --- ReDoS / performance hardening -----------------------------------------
#
# M2 shipped a real, independently-reproduced O(n^2) DoS (XML entity
# expansion in the pom.xml parser). This module deliberately does not use a
# naive `.*?` (lazy dot-star, DOTALL) PEM pattern applied repeatedly via
# findall/search, because that shape re-attempts a failed full-string lazy
# scan at every `-----BEGIN...-----` occurrence -- confirmed quadratic
# (500 -> 4000 repeated unterminated BEGIN blocks scales ~as n^2, and a
# 2 MB adversarial payload -- the exact size this scanner's MAX_READ_BYTES
# cap allows through -- takes on the order of minutes). These tests pin a
# generous wall-clock ceiling against that exact attack shape so a future
# change back to the naive form fails loudly in CI rather than only in
# adversarial review.


def test_redact_is_fast_on_many_unterminated_pem_begins():
    """Many `-----BEGIN ... PRIVATE KEY-----` occurrences with no matching
    END anywhere must not trigger quadratic blowup."""
    fragment = "-----BEGIN X PRIVATE KEY-----\n"
    text = fragment * 20000  # ~620 KB, no END anywhere
    start = time.perf_counter()
    _redacted, counts = redact(text)
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0, f"redact() took {elapsed:.2f}s on unterminated-PEM input (possible ReDoS)"
    assert counts.get("private_key", 0) == 0


def test_redact_is_fast_at_max_read_bytes_scale():
    """A ~2 MB adversarial payload (the largest single read this scanner
    ever performs, per fsutil.MAX_READ_BYTES) must redact in well under a
    second, not minutes."""
    fragment = "-----BEGIN X PRIVATE KEY-----\n"
    text = fragment * (2 * 1024 * 1024 // len(fragment))
    start = time.perf_counter()
    redact(text)
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0, f"redact() took {elapsed:.2f}s on a 2MB adversarial payload"


def test_redact_is_fast_on_long_runs_of_pattern_alphabet():
    """Long runs of characters that are valid members of a pattern's
    character class (but never complete a match) must not cause blowup for
    any of the non-PEM patterns either."""
    text = "AKIA" + "A" * 500000
    start = time.perf_counter()
    redact(text)
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0


PATTERN_TYPE_NAMES = {
    "aws_access_key",
    "github_pat",
    "slack_token",
    "jwt",
    "private_key",
}


def test_counts_keys_are_exact_type_names():
    text = (
        "AKIAIOSFODNN7EXAMPLE ghp_16C7e42F292c69ABCDEFGHIJKLM "
        "xoxb-111-222-abcdefghijklmnop "
        "eyJhbGciOi.eyJzdWIiOi.J-K_9 "
        "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"
    )
    _, counts = redact(text)
    assert set(counts.keys()) <= PATTERN_TYPE_NAMES
    assert set(counts.keys()) == PATTERN_TYPE_NAMES


def test_find_secrets_gives_line_and_type_in_order():
    # Joined from pieces so secret scanners do not report this file.
    aws = "AKIA" + "ABCDEFGH23456789"
    pem = "-----BEGIN " + "PRIVATE KEY-----\nc2FtcGxl\n-----END " + "PRIVATE KEY-----"
    text = f"intro\n{pem}\nthen {aws} and {aws}\n"

    assert find_secrets(text) == [(2, "private_key"), (5, "aws_access_key"), (5, "aws_access_key")]


def test_find_secrets_is_empty_for_ordinary_text():
    assert find_secrets("commit 550e8400 uses API_SECRET\n") == []


def test_find_secrets_stays_fast_when_every_line_matches():
    text = ("AKIA" + "ABCDEFGH23456789" + "\n") * 50_000
    start = time.perf_counter()
    assert len(find_secrets(text)) == 50_000
    assert time.perf_counter() - start < 2.0


# --- Unterminated excerpts and PGP secret keys -------------------------------
#
# Markers are joined from pieces and the base64 is built from counting bytes,
# so secret scanners do not report this file and no real key material is here.
_DASHES = "-----"
_RSA_BEGIN = _DASHES + "BEGIN RSA " + "PRIVATE KEY" + _DASHES
_RSA_END = _DASHES + "END RSA " + "PRIVATE KEY" + _DASHES
_PGP_BEGIN = _DASHES + "BEGIN PGP " + "PRIVATE KEY BLOCK" + _DASHES
_PGP_END = _DASHES + "END PGP " + "PRIVATE KEY BLOCK" + _DASHES
# The token redact() writes, taken from a block it already handles.
_KEY_TOKEN = redact(f"{_RSA_BEGIN}\nabc\n{_RSA_END}")[0]


def _b64_line(first: int) -> str:
    """64 characters of base64 from 48 counting bytes starting at ``first``."""
    return base64.b64encode(bytes(range(first, first + 48))).decode()


def test_unterminated_key_excerpt_is_redacted_through_its_last_base64_line() -> None:
    lines = "\n".join(_b64_line(n) for n in (0, 48, 96))
    text = f"intro\n{_RSA_BEGIN}\n{lines}\nand the rest of the README\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f"intro\n{_KEY_TOKEN}\nand the rest of the README\n"
    assert find_secrets(text) == [(2, "private_key")]


def test_unterminated_encrypted_key_excerpt_with_headers_and_blank_line_is_redacted() -> None:
    text = (
        f"{_RSA_BEGIN}\n"
        "Proc-Type: 4,ENCRYPTED\n"
        "DEK-Info: AES-256-CBC,00112233445566778899AABBCCDDEEFF\n"
        "\n"
        f"{_b64_line(0)}\n{_b64_line(48)}\n"
        "tail text\n"
    )

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f"{_KEY_TOKEN}\ntail text\n"
    assert find_secrets(text) == [(1, "private_key")]


def test_a_begin_marker_without_key_material_after_it_is_left_alone() -> None:
    texts = [
        f"Keys start with a {_RSA_BEGIN} line, so look for that.\n",
        f"{_RSA_BEGIN}\nThis line is prose, not key material.\n{_b64_line(0)}\n",
        f"{_RSA_BEGIN}\n\nA blank line and then prose.\n",
        f"{_RSA_BEGIN}",
    ]
    for text in texts:
        assert redact(text) == (text, {}), text
        assert find_secrets(text) == [], text


def test_complete_pgp_secret_key_block_is_redacted_as_one_span() -> None:
    text = (
        f"before\n{_PGP_BEGIN}\nVersion: GnuPG v2\nComment: fake key for a test\n\n"
        f"{_b64_line(0)}\n{_b64_line(48)}\n=AbCd\n{_PGP_END}\nafter\n"
    )

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f"before\n{_KEY_TOKEN}\nafter\n"
    assert find_secrets(text) == [(2, "private_key")]


def test_unterminated_pgp_secret_key_excerpt_is_redacted() -> None:
    text = f"{_PGP_BEGIN}\nVersion: GnuPG v2\n\n{_b64_line(0)}\n{_b64_line(48)}\nafter\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f"{_KEY_TOKEN}\nafter\n"


def test_two_unterminated_excerpts_give_two_findings() -> None:
    text = f"{_RSA_BEGIN}\n{_b64_line(0)}\nfirst\n{_RSA_BEGIN}\n{_b64_line(48)}\n{_b64_line(96)}\nsecond\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 2}
    assert redacted == f"{_KEY_TOKEN}\nfirst\n{_KEY_TOKEN}\nsecond\n"
    assert find_secrets(text) == [(1, "private_key"), (4, "private_key")]


def test_unterminated_excerpt_then_complete_block_give_two_separate_findings() -> None:
    text = f"{_RSA_BEGIN}\n{_b64_line(0)}\nmiddle\n{_RSA_BEGIN}\n{_b64_line(48)}\n{_RSA_END}\nend\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 2}
    assert redacted == f"{_KEY_TOKEN}\nmiddle\n{_KEY_TOKEN}\nend\n"
    assert find_secrets(text) == [(1, "private_key"), (4, "private_key")]


def test_a_bare_marker_does_not_hide_a_complete_key_later_on_the_same_line() -> None:
    # No line break anywhere: the key is written with escaped newlines, as in JSON.
    key = f"{_RSA_BEGIN}\\n{_b64_line(0)}\\n{_RSA_END}"
    text = f'The marker {_RSA_BEGIN} opens a key such as "{key}".'

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f'The marker {_RSA_BEGIN} opens a key such as "{_KEY_TOKEN}".'


def test_a_bare_marker_does_not_hide_a_complete_key_on_a_following_header_like_line() -> None:
    # "key: ..." reads as an armor header, so the walk from the bare marker
    # used to pass over it and the complete key inside was never judged.
    key = f"{_RSA_BEGIN}\\n{_b64_line(0)}\\n{_RSA_END}"
    text = f'{_RSA_BEGIN}\nkey: "{key}"\n'

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f'{_RSA_BEGIN}\nkey: "{_KEY_TOKEN}"\n'
    assert find_secrets(text) == [(2, "private_key")]


def test_an_excerpt_inside_the_comment_lines_of_another_excerpt_is_still_found() -> None:
    text = f"{_RSA_BEGIN}\nComment: {_RSA_BEGIN}\n{_b64_line(0)}\ntail\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert _b64_line(0) not in redacted
    assert redacted.endswith("\ntail\n")


def test_a_block_that_shares_its_dashes_with_the_previous_end_marker_is_redacted() -> None:
    first = f"{_RSA_BEGIN}\n{_b64_line(0)}\n{_RSA_END}"
    second = f"{_RSA_BEGIN}\n{_b64_line(48)}\n{_RSA_END}"
    text = first + second[len(_DASHES) :]

    redacted, counts = redact(text)

    assert counts == {"private_key": 2}
    assert _b64_line(0) not in redacted
    assert _b64_line(48) not in redacted


def test_redact_is_fast_on_many_begin_markers_inside_header_like_lines() -> None:
    # Measured 2026-12-22: about 0.1 s. Each walk stops at the next marker, so
    # the header-like lines are not walked again from every marker before them.
    text = f"Comment: {_RSA_BEGIN}\n" * 40_000

    start = time.perf_counter()
    redacted, counts = redact(text)

    assert time.perf_counter() - start < 2.0
    assert counts == {}
    assert redacted == text


def test_a_cut_off_key_on_one_line_with_escaped_newlines_is_redacted() -> None:
    # JSON and .env files hold a key as one line with "\\n" between its lines.
    text = f'"key": "{_RSA_BEGIN}\\n{_b64_line(0)}\\r\\n{_b64_line(48)}...", "next": 1\n'

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f'"key": "{_KEY_TOKEN}...", "next": 1\n'
    assert find_secrets(text) == [(1, "private_key")]


def test_a_cut_off_one_line_key_before_a_complete_key_is_redacted_too() -> None:
    cut_off = f"{_RSA_BEGIN}\\n{_b64_line(0)}\\n{_b64_line(48)}"
    complete = f"{_RSA_BEGIN}\\n{_b64_line(96)}\\n{_RSA_END}"
    text = f'{{"a": "{cut_off}", "b": "{complete}"}}\n'

    redacted, counts = redact(text)

    assert counts == {"private_key": 2}
    assert redacted == f'{{"a": "{_KEY_TOKEN}", "b": "{_KEY_TOKEN}"}}\n'


@pytest.mark.parametrize("prefix", ["> ", "# ", "// ", " * ", "    ", '"'], ids=repr)
def test_a_quoted_or_commented_key_excerpt_is_redacted(prefix: str) -> None:
    text = f"{prefix}{_RSA_BEGIN}\n{prefix}{_b64_line(0)}\n{prefix}{_b64_line(48)}\n{prefix}...\nafter\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 1}
    assert redacted == f"{prefix}{_KEY_TOKEN}\n{prefix}...\nafter\n"


def test_key_text_before_a_later_complete_key_is_redacted_whatever_its_form() -> None:
    # Until 2026-12-22 the first marker paired with the only END, so all of
    # this was one redacted block. Coverage must not be weaker than that.
    text = (
        f'key = "{_RSA_BEGIN}\\n" +\n'
        f'    "{_b64_line(0)}\\n" +\n'
        "    more_lines()\n"
        f"{_RSA_BEGIN}\n{_b64_line(48)}\n{_RSA_END}\n"
    )

    redacted, counts = redact(text)

    assert counts == {"private_key": 2}
    assert _b64_line(0) not in redacted
    assert _b64_line(48) not in redacted
    assert "more_lines()" in redacted


def test_key_text_after_a_gap_in_an_excerpt_is_redacted_when_a_complete_key_follows() -> None:
    text = f"{_RSA_BEGIN}\n{_b64_line(0)}\n...\n{_b64_line(48)}\nprose\n{_RSA_BEGIN}\n{_b64_line(96)}\n{_RSA_END}\n"

    redacted, counts = redact(text)

    assert counts == {"private_key": 2}
    assert redacted == f"{_KEY_TOKEN}\nprose\n{_KEY_TOKEN}\n"


def test_redact_is_fast_on_many_begin_markers_before_one_end_marker() -> None:
    # Measured 2026-12-22: about 0.2 s. The text between two markers is searched
    # once, from the first of them only.
    text = f"{_RSA_BEGIN} then x {_b64_line(0)} y\n" * 20_000 + _RSA_END

    start = time.perf_counter()
    _, counts = redact(text)

    assert time.perf_counter() - start < 2.0
    assert counts == {"private_key": 20_000}


def test_redact_is_fast_on_many_unterminated_begins_each_with_one_base64_line() -> None:
    # Every BEGIN here walks forward; measured 0.12s on 2026-12-22 (Python 3.14, Windows 11).
    fragment = f"{_DASHES}BEGIN X PRIVATE KEY{_DASHES}\n{_b64_line(0)}\n"
    text = fragment * 20000  # ~1.9 MB, no END anywhere
    start = time.perf_counter()
    _redacted, counts = redact(text)
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0, f"redact() took {elapsed:.2f}s on unterminated excerpts (possible quadratic walk)"
    assert counts == {"private_key": 20000}
