import base64

import pytest
from repomapper.scan.secrets import (
    SUSPICIOUS_KEY_PATTERN,
    config_keys_only,
    redact_config_line,
    shannon_entropy,
)

# --- shannon_entropy --------------------------------------------------------


def test_shannon_entropy_empty_string_is_zero():
    assert shannon_entropy("") == 0.0


def test_shannon_entropy_single_repeated_char_is_zero():
    assert shannon_entropy("aaaaaaaaaa") == 0.0


def test_shannon_entropy_high_entropy_string_above_threshold():
    assert shannon_entropy("Zx9pQm3vLk7wRt2nBc8dFgHj") >= 4.0


def test_shannon_entropy_uuid_below_threshold():
    """A UUID's hex+dash alphabet is well below the 4.0 bits/char threshold
    used to gate entropy-based redaction -- this is part of why a UUID under
    a benign key must survive (see test_env_style_false_positive_guard)."""
    assert shannon_entropy("550e8400-e29b-41d4-a716-446655440000") < 4.0


def test_shannon_entropy_matches_standard_formula():
    # "aabb" -> two symbols, each with probability 0.5 -> entropy == 1.0 bit
    assert shannon_entropy("aabb") == 1.0


# --- SUSPICIOUS_KEY_PATTERN --------------------------------------------------


def test_suspicious_key_pattern_matches_expected_names():
    for key in [
        "API_SECRET",
        "secret",
        "SECRET_KEY",
        "auth_token",
        "TOKEN",
        "db_pwd",
        "password",
        "PASSWD",
        "credential",
        "CREDENTIALS",
        "api_key",
        "api-key",
        "apikey",
        "PRIVATE_KEY",
        "ENCRYPTION_KEY",
        "ACCESS_KEY",
        "auth_key",
        "SESSION_TOKEN",
        "master_key",
        "KEY",
        "key",
    ]:
        assert SUSPICIOUS_KEY_PATTERN.search(key), f"expected {key!r} to match"


def test_suspicious_key_pattern_does_not_match_benign_names():
    for key in ["commit", "DB_HOST", "username", "region", "timeout", "version"]:
        assert not SUSPICIOUS_KEY_PATTERN.search(key), f"expected {key!r} not to match"


def test_suspicious_key_pattern_does_not_match_benign_key_suffixed_names():
    # Regression for a post-M4-review finding: the original pattern matched
    # "key" as a bare substring, so it flagged every one of these -- a 100%
    # false-positive rate on realistic non-secret "*_key" field names that
    # have nothing to do with secret material.
    for key in [
        "cache_key",
        "sort_key",
        "s3_object_key",
        "primary_key",
        "partition_key",
        "idempotency_key",
        "foreign_key",
        "map_key",
        "keyword",
    ]:
        assert not SUSPICIOUS_KEY_PATTERN.search(key), f"expected {key!r} not to match"


# --- redact_config_line ------------------------------------------------------


def test_suspicious_key_high_entropy_value_redacted():
    line = "API_SECRET=Zx9pQm3vLk7wRt2nBc8dFgHj"
    redacted, counts = redact_config_line(line)
    assert redacted.endswith("‹redacted:entropy›")
    assert redacted.startswith("API_SECRET=")
    assert "Zx9pQm3vLk7wRt2nBc8dFgHj" not in redacted
    assert counts == {"entropy": 1}


def test_suspicious_key_long_low_entropy_value_still_redacted_by_length():
    """len(value) >= 20 alone is sufficient even if entropy is unremarkable
    (e.g. a long low-variety placeholder-looking string) -- the OR in the
    spec means length is an independent trigger, not just a tiebreaker."""
    line = "SECRET_KEY=aaaaaaaaaaaaaaaaaaaaaaaa"  # 24 chars, entropy 0
    redacted, counts = redact_config_line(line)
    assert redacted.endswith("‹redacted:entropy›")
    assert counts == {"entropy": 1}


def test_benign_key_uuid_value_preserved():
    """The false-positive guard: a UUID/commit-hash-shaped value under a
    NON-suspicious key must survive completely untouched, regardless of its
    length or entropy."""
    line = "commit=550e8400-e29b-41d4-a716-446655440000"
    redacted, counts = redact_config_line(line)
    assert "550e8400-e29b-41d4-a716-446655440000" in redacted
    assert redacted == line
    assert counts == {}


def test_suspicious_key_short_low_entropy_value_preserved():
    """A suspicious key with a short, low-entropy value (below BOTH the
    length and entropy thresholds) is left alone -- redaction is gated on
    the value actually looking secret-shaped, not merely on the key name."""
    line = "API_KEY=abc"
    redacted, counts = redact_config_line(line)
    assert redacted == line
    assert counts == {}


def test_colon_shaped_line_suspicious_key_redacted():
    line = "password: Zx9pQm3vLk7wRt2nBc8dFgHj"
    redacted, counts = redact_config_line(line)
    assert "Zx9pQm3vLk7wRt2nBc8dFgHj" not in redacted
    assert counts == {"entropy": 1}


def test_colon_shaped_line_benign_key_preserved():
    line = "commit: 550e8400-e29b-41d4-a716-446655440000"
    redacted, counts = redact_config_line(line)
    assert redacted == line
    assert counts == {}


def test_quoted_value_stripped_before_length_entropy_check():
    line = 'API_SECRET="Zx9pQm3vLk7wRt2nBc8dFgHj"'
    redacted, counts = redact_config_line(line)
    assert "Zx9pQm3vLk7wRt2nBc8dFgHj" not in redacted
    assert counts == {"entropy": 1}


def test_non_key_value_shaped_line_passes_through_unchanged():
    for line in [
        "# this is a comment",
        "",
        "   ",
        "just some prose with no equals or colon",
        "def foo():",
    ]:
        redacted, counts = redact_config_line(line)
        assert redacted == line
        assert counts == {}


def test_comment_line_with_suspicious_word_not_treated_as_key_value():
    """A `#`-prefixed comment line must never be parsed as KEY=VALUE, even
    if it happens to contain a suspicious-looking word before an '='."""
    line = "# API_SECRET=example, replace me"
    redacted, counts = redact_config_line(line)
    assert redacted == line
    assert counts == {}


def test_first_equals_sign_used_as_split_point():
    """A value containing '=' itself (e.g. base64 padding) must not confuse
    the KEY/VALUE split -- only the first '=' separates key from value."""
    line = "API_SECRET=Zx9pQm3vLk7wRt2nBc8dFgHj=="
    redacted, counts = redact_config_line(line)
    assert redacted.startswith("API_SECRET=")
    assert "Zx9pQm3vLk7wRt2nBc8dFgHj==" not in redacted
    assert counts == {"entropy": 1}


def test_export_prefixed_env_line_still_recognizes_key():
    """`export KEY=VALUE` is a common .env/shell-sourced convention; the key
    extracted for the suspicious-pattern check should still be the real
    variable name, not the literal string "export KEY"."""
    line = "export DB_PASSWORD=Zx9pQm3vLk7wRt2nBc8dFgHj"
    redacted, counts = redact_config_line(line)
    assert "Zx9pQm3vLk7wRt2nBc8dFgHj" not in redacted
    assert counts == {"entropy": 1}


# --- config_keys_only --------------------------------------------------------


def test_env_keys_only_hides_all_values():
    keys = config_keys_only(".env", "DB_HOST=localhost\nDB_PASSWORD=hunter2\n")
    assert keys == ["DB_HOST", "DB_PASSWORD"]
    assert "hunter2" not in "".join(keys)
    assert "localhost" not in "".join(keys)


def test_env_variant_filenames_recognized():
    for name in [".env", ".env.local", ".env.production", ".env.test"]:
        keys = config_keys_only(name, "SECRET=abc123\n")
        assert keys == ["SECRET"]


def test_pem_file_keys_only():
    keys = config_keys_only("certs/server.pem", "issuer=example.com\nserial=0102030405\n")
    assert keys == ["issuer", "serial"]


def test_key_file_keys_only():
    keys = config_keys_only("id_rsa.key", "comment=my laptop key\n")
    assert keys == ["comment"]


def test_id_rsa_keys_only():
    keys = config_keys_only("id_rsa", "not really key=value shaped but check anyway\n")
    # id_rsa itself is typically opaque binary/base64 body with no KEY=VALUE
    # lines at all -- config_keys_only must not crash and should simply
    # return whatever KEY=VALUE-shaped lines (if any) it can parse, never
    # values.
    assert "value" not in keys


def test_id_rsa_pub_recognized_via_id_rsa_star_pattern():
    keys = config_keys_only("id_rsa.pub", "type=ssh-rsa\n")
    assert keys == ["type"]


def test_keystore_and_p12_and_pfx_keys_only():
    for name in ["app.keystore", "cert.p12", "cert.pfx"]:
        keys = config_keys_only(name, "alias=mykey\npassword=hunter2\n")
        joined = "".join(keys)
        assert "hunter2" not in joined
        assert keys == ["alias", "password"]


def test_config_keys_only_never_includes_values_even_high_entropy():
    """Per design §3 C1 ("never read value-bodies"), config_keys_only must
    discard values unconditionally for sensitive files -- not even
    entropy-checked -- unlike redact_config_line's conditional redaction."""
    keys = config_keys_only(".env", "DB_PASSWORD=hunter2\n")
    assert keys == ["DB_PASSWORD"]
    assert "hunter2" not in "".join(keys)


def test_config_keys_only_non_sensitive_filename_returns_empty():
    """A file that doesn't match any sensitive pattern is not this
    function's concern -- it returns no keys rather than guessing."""
    keys = config_keys_only("src/main.py", "DB_PASSWORD=hunter2\n")
    assert keys == []


def test_config_keys_only_sorted_or_source_order_documented():
    """Keys are returned in file order (not sorted), matching a human's
    mental model of "the keys as they appear in the file" -- verified
    explicitly since this differs from most other list outputs in this
    scanner, which are sorted for determinism at the aggregate level."""
    keys = config_keys_only(".env", "Z_VAR=1\nA_VAR=2\n")
    assert keys == ["Z_VAR", "A_VAR"]


def test_config_keys_only_skips_comments_and_blank_lines():
    text = "# a comment\n\nDB_HOST=localhost\n  \n# another\nDB_PORT=5432\n"
    keys = config_keys_only(".env", text)
    assert keys == ["DB_HOST", "DB_PORT"]


# Base64 of 32 counting bytes: key-shaped text with "=" padding, and no real key.
_PADDED_BASE64 = base64.urlsafe_b64encode(bytes(range(32))).decode()


def test_padded_base64_key_material_is_not_reported_as_a_key_name():
    assert len(_PADDED_BASE64) == 44
    assert _PADDED_BASE64.endswith("=")
    for name in ["secret.key", "deploy/app.pem", ".env"]:
        assert config_keys_only(name, _PADDED_BASE64 + "\n") == [], name


def test_a_pem_body_ending_in_double_padded_base64_yields_no_key_from_that_line():
    last_line = base64.urlsafe_b64encode(bytes(range(40, 71))).decode()
    assert last_line.endswith("==")
    assert any(c.isupper() for c in last_line)
    assert any(c.islower() for c in last_line)
    text = f"-----BEGIN PRIVATE KEY-----\nissuer=example.com\n{last_line}\n-----END PRIVATE KEY-----\n"

    assert config_keys_only("server.pem", text) == ["issuer"]


def test_a_padded_continuation_line_of_a_multiline_env_value_is_not_a_key():
    text = f'DB_HOST=localhost\nPRIVATE_KEY="-----BEGIN PRIVATE KEY-----\n{_PADDED_BASE64}\n-----END"\nDB_PORT=5432\n'

    assert config_keys_only(".env", text) == ["DB_HOST", "PRIVATE_KEY", "DB_PORT"]


def test_single_case_empty_assignments_in_an_env_example_are_kept():
    text = "DEBUG=\nNEXT_PUBLIC_API_URL=\nlower_case_key=\n"

    assert config_keys_only(".env.example", text) == ["DEBUG", "NEXT_PUBLIC_API_URL", "lower_case_key"]


@pytest.mark.parametrize(
    ("quote", "tail"),
    [('"', '"'), ("'", "'"), ('"', '",'), ('"', '";'), ('"', '" '), ("", "\\"), ("", "`"), ("", ","), ("", ";")],
)
def test_padded_base64_at_the_end_of_a_multiline_value_is_not_a_key(quote, tail):
    # The last line of a multi-line value is base64, its padding, and then the
    # closing quote or what a JSON, shell or properties file puts after it.
    one_pad = _PADDED_BASE64
    two_pads = base64.urlsafe_b64encode(bytes(range(40, 71))).decode()
    assert two_pads.endswith("==")
    for last_line in (one_pad, two_pads):
        text = f"DB_HOST=localhost\nSIGNING_KEY={quote}first-line\n{last_line}{tail}\nDB_PORT=5432\n"

        assert config_keys_only(".env", text) == ["DB_HOST", "SIGNING_KEY", "DB_PORT"], last_line + tail


def test_a_quote_that_never_closes_hides_the_keys_after_it_and_shows_no_value():
    text = f'DB_HOST=localhost\nSIGNING_KEY="first-line\n{_PADDED_BASE64}\nDB_PORT=5432\n'

    assert config_keys_only(".env", text) == ["DB_HOST", "SIGNING_KEY"]


def test_a_single_case_key_with_an_empty_quoted_value_is_still_kept():
    assert config_keys_only(".env.example", "DEBUG=\"\"\nlower_case_key=''\n") == ["DEBUG", "lower_case_key"]


@pytest.mark.parametrize("tail", ['" # production key', '")', '"}', '" && echo done'])
def test_no_line_inside_a_quoted_multiline_value_is_read_as_an_assignment(tail):
    # The value opened by SIGNING_KEY=" runs until the next double quote, so
    # nothing before that quote is a key, whatever follows it on its line.
    text = f'DB_HOST=localhost\nSIGNING_KEY="first-line\nmiddle: line\n{_PADDED_BASE64}{tail}\nDB_PORT=5432\n'

    assert config_keys_only(".env", text) == ["DB_HOST", "SIGNING_KEY", "DB_PORT"]


def test_a_quoted_value_that_closes_on_its_own_line_does_not_hide_the_next_key():
    text = 'A="one"\nB=\'two\' # note\nC="it\'s fine"\nD=plain\n'

    assert config_keys_only(".env", text) == ["A", "B", "C", "D"]
