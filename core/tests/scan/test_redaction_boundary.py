import base64
import json
import time
from pathlib import Path

from repomapper.scan.secrets import scan_and_redact_repo_text


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_end_to_end_no_secret_substring_survives(tmp_path):
    """The exact integration scenario from the task brief: a .env file with
    a password, and a README containing an inline AWS-key-shaped string in
    a code block. No secret substring may appear ANYWHERE in the combined
    output of the redaction pipeline over this repo's content."""
    password_value = "hunter2-super-secret-value"
    aws_key_value = "AKIAIOSFODNN7EXAMPLE"

    _write(
        tmp_path,
        ".env",
        f"DB_HOST=localhost\nDB_PASSWORD={password_value}\n",
    )
    _write(
        tmp_path,
        "README.md",
        f"# My Project\n\nExample config:\n\n```\nAWS_ACCESS_KEY_ID={aws_key_value}\n```\n",
    )

    files = [".env", "README.md"]
    result = scan_and_redact_repo_text(tmp_path, files)

    combined_output = json.dumps(result, ensure_ascii=False)
    assert password_value not in combined_output
    assert aws_key_value not in combined_output
    assert "hunter2" not in combined_output

    # (b) .env's keys are surfaced as keys-only.
    assert result["config_files"][".env"] == ["DB_HOST", "DB_PASSWORD"]

    # (c) a total redaction count >= 2 is reported (the AWS key from the
    # README is one; DB_PASSWORD's value being withheld via keys-only is a
    # distinct guarantee from counted "redactions" -- the count itself must
    # still be >= 2 to satisfy the brief, so the aggregate also folds in the
    # keys-only file's own value-count as part of the tally).
    assert result["secrets_redacted"]["count"] >= 2


def test_secrets_redacted_schema_shape(tmp_path):
    _write(tmp_path, "a.py", "AWS_KEY = 'AKIAIOSFODNN7EXAMPLE'\n")
    result = scan_and_redact_repo_text(tmp_path, ["a.py"])
    assert set(result.keys()) >= {"secrets_redacted", "config_files"}
    assert set(result["secrets_redacted"].keys()) == {"count", "by_type"}
    assert isinstance(result["secrets_redacted"]["count"], int)
    assert isinstance(result["secrets_redacted"]["by_type"], dict)
    assert result["secrets_redacted"]["by_type"]["aws_access_key"] == 1
    assert result["secrets_redacted"]["count"] == 1


def test_sensitive_file_never_routes_through_global_redact(tmp_path):
    """A sensitive file (.env) must go through config_keys_only, not the
    line-level entropy redactor or the global pattern redactor -- its
    values must never appear in ANY intermediate representation, not just
    the final one."""
    _write(tmp_path, ".env", "API_SECRET=hunter2\n")
    result = scan_and_redact_repo_text(tmp_path, [".env"])
    combined = json.dumps(result)
    assert "hunter2" not in combined
    assert result["config_files"][".env"] == ["API_SECRET"]


def test_sensitive_file_discards_carry_their_own_by_type_bucket(tmp_path):
    """A whole-value discard from a .env-shaped file is not an entropy
    decision -- no entropy was measured, the value was dropped because of
    the filename alone. Bucketing it under "entropy" made the entropy
    count mean something other than what it says, and every guide had to
    spend a paragraph of prose explaining that away."""
    _write(tmp_path, ".env", "API_SECRET=hunter2\nDB_PASSWORD=swordfish99\n")
    result = scan_and_redact_repo_text(tmp_path, [".env"])
    assert result["secrets_redacted"]["by_type"] == {"sensitive_file": 2}


def test_entropy_bucket_counts_only_entropy_gated_redactions(tmp_path):
    """With both kinds present, each lands in its own bucket: the .env
    discard is a filename decision, the config-line redaction is the
    entropy heuristic proper."""
    _write(tmp_path, ".env", "API_SECRET=hunter2\n")
    _write(tmp_path, "config.yaml", "password: Zx9pQm3vLk7wRt2nBc8dFgHj\n")
    result = scan_and_redact_repo_text(tmp_path, [".env", "config.yaml"])
    assert result["secrets_redacted"]["by_type"] == {
        "sensitive_file": 1,
        "entropy": 1,
    }
    assert result["secrets_redacted"]["count"] == 2


def test_config_like_files_get_both_line_level_and_global_redaction(tmp_path):
    """A YAML config file should have its suspicious KEY: VALUE lines
    entropy-redacted AND still be scanned by the global high-precision
    patterns, since a config file can also embed a vendor-shaped secret
    (e.g. inside a nested/quoted value redact_config_line's line-level
    KEY=VALUE grammar does not parse)."""
    _write(
        tmp_path,
        "config.yaml",
        'database:\n  password: Zx9pQm3vLk7wRt2nBc8dFgHj\nnested_secret: "AKIAIOSFODNN7EXAMPLE"\n',
    )
    result = scan_and_redact_repo_text(tmp_path, ["config.yaml"])
    combined = json.dumps(result)
    assert "Zx9pQm3vLk7wRt2nBc8dFgHj" not in combined
    assert "AKIAIOSFODNN7EXAMPLE" not in combined
    assert result["secrets_redacted"]["count"] >= 2


def test_ordinary_source_file_gets_global_redact_only(tmp_path):
    _write(tmp_path, "src/client.py", "TOKEN = 'ghp_16C7e42F292c69ABCDEFGHIJKLM'\n")
    result = scan_and_redact_repo_text(tmp_path, ["src/client.py"])
    combined = json.dumps(result)
    assert "ghp_16C7e42F292c69ABCDEFGHIJKLM" not in combined
    assert result["secrets_redacted"]["by_type"]["github_pat"] == 1


def test_file_with_no_secrets_contributes_nothing(tmp_path):
    _write(tmp_path, "src/clean.py", "def add(a, b):\n    return a + b\n")
    result = scan_and_redact_repo_text(tmp_path, ["src/clean.py"])
    assert result["secrets_redacted"]["count"] == 0
    assert result["secrets_redacted"]["by_type"] == {}


def test_multiple_files_counts_aggregate_across_all(tmp_path):
    _write(tmp_path, "a.py", "AKIAIOSFODNN7EXAMPLE\n")
    _write(tmp_path, "b.py", "ghp_16C7e42F292c69ABCDEFGHIJKLM\n")
    result = scan_and_redact_repo_text(tmp_path, ["a.py", "b.py"])
    assert result["secrets_redacted"]["count"] == 2
    assert result["secrets_redacted"]["by_type"] == {
        "aws_access_key": 1,
        "github_pat": 1,
    }


def test_binary_file_skipped_without_crashing(tmp_path):
    path = tmp_path / "blob.bin"
    path.write_bytes(b"\x00\x01AKIAIOSFODNN7EXAMPLE\x00")
    result = scan_and_redact_repo_text(tmp_path, ["blob.bin"])
    assert result["secrets_redacted"]["count"] == 0


def test_missing_file_skipped_without_crashing(tmp_path):
    result = scan_and_redact_repo_text(tmp_path, ["does/not/exist.py"])
    assert result["secrets_redacted"]["count"] == 0


def test_empty_files_list_yields_empty_result(tmp_path):
    result = scan_and_redact_repo_text(tmp_path, [])
    assert result["secrets_redacted"] == {"count": 0, "by_type": {}}
    assert result["config_files"] == {}


def test_non_sensitive_non_config_file_not_in_config_files(tmp_path):
    _write(tmp_path, "src/main.py", "x = 1\n")
    result = scan_and_redact_repo_text(tmp_path, ["src/main.py"])
    assert "src/main.py" not in result["config_files"]


def test_pem_key_file_routes_to_keys_only_not_global_redact(tmp_path):
    """A *.pem file containing an actual PEM block: config_keys_only takes
    over and the raw base64 body must never leak via a fallback to global
    redact() -- the whole point of routing priority is that a
    sensitive-filename match short-circuits before global redact ever sees
    the file's real content. A real PEM body has no KEY=VALUE lines, so
    config_keys_only correctly yields no keys and the file does not appear
    in config_files at all (per its documented "no recognized lines -> no
    entry" contract) -- what matters here is that the body never surfaces
    through any *other* path either, i.e. there is no fallback to
    redact()/redact_config_line once a file is identified as sensitive."""
    body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7VJTUt9Us8cKj"
    _write(
        tmp_path,
        "server.pem",
        f"-----BEGIN RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----\n",
    )
    result = scan_and_redact_repo_text(tmp_path, ["server.pem"])
    combined = json.dumps(result)
    assert body not in combined
    assert "BEGIN RSA PRIVATE KEY" not in combined
    # No KEY=VALUE lines in a real PEM body -> config_keys_only returns [],
    # so this sensitive file legitimately contributes nothing to either
    # output field, not a leak.
    assert "server.pem" not in result["config_files"]
    assert result["secrets_redacted"]["count"] == 0


def test_padded_base64_in_a_key_file_never_reaches_the_redaction_result(tmp_path):
    padded = base64.urlsafe_b64encode(bytes(range(32))).decode()
    _write(tmp_path, "secret.key", padded + "\n")
    _write(tmp_path, ".env", f"API_URL=https://x.example\n{padded}\n")

    result = scan_and_redact_repo_text(tmp_path, ["secret.key", ".env"])

    combined = json.dumps(result)
    assert padded not in combined
    assert padded.rstrip("=") not in combined
    assert result["config_files"] == {".env": ["API_URL"]}


def test_orchestration_layer_is_fast_on_adversarial_files_at_max_read_bytes(tmp_path):
    """Pipeline-level ReDoS regression: exercises the routing layer itself
    (not just the individual redact()/redact_config_line functions in
    isolation) with two simultaneous ~2 MB adversarial files -- a
    config-like file (.yaml) full of unterminated PEM BEGIN markers (the
    exact shape that was quadratic before _find_pem_spans, see
    test_secrets.py) run through the per-line redact_config_line loop AND
    the whole-file redact() pass, plus a sensitive .env-pattern file with a
    single very long value. Both are at fsutil.MAX_READ_BYTES scale, the
    largest single read this scanner ever performs on one file. A
    regression back to quadratic behavior anywhere in the routing chain
    must fail this test rather than only surface in adversarial review."""
    fragment = "-----BEGIN X PRIVATE KEY-----\n"
    big_text = fragment * (2 * 1024 * 1024 // len(fragment))
    _write(tmp_path, "suspicious.yaml", big_text)
    _write(tmp_path, ".env", "DB_PASSWORD=" + ("a" * 2_000_000))

    start = time.perf_counter()
    scan_and_redact_repo_text(tmp_path, ["suspicious.yaml", ".env"])
    elapsed = time.perf_counter() - start
    assert elapsed < 3.0, f"scan_and_redact_repo_text took {elapsed:.2f}s on 2 adversarial 2MB files"


def test_env_file_starting_with_a_byte_order_mark_keeps_its_first_key(tmp_path: Path) -> None:
    # Windows editors write the UTF-8 byte order mark; it must not glue itself to the first key.
    (tmp_path / ".env").write_bytes(b"\xef\xbb\xbfAPI_KEY=abc\nDB_URL=x\n")

    result = scan_and_redact_repo_text(tmp_path, [".env"])

    assert result["config_files"] == {".env": ["API_KEY", "DB_URL"]}
