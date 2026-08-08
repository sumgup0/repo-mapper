from repomapper.scan import fsutil
from repomapper.scan.fsutil import MAX_READ_BYTES, count_lines, is_binary
from repomapper.scan.languages import language_stats


def test_null_byte_file_is_binary_and_loc_zero(tmp_path):
    binf = tmp_path / "data.py"
    # Two newlines but also a NUL byte -> must be treated as binary.
    binf.write_bytes(b"line1\n\x00line2\n")
    assert is_binary(binf) is True

    stats = language_stats(tmp_path, ["data.py"])
    # Still counted as a file, but contributes 0 LOC because it is binary.
    assert stats["python"] == {"files": 1, "loc": 0}


def test_text_file_is_not_binary(tmp_path):
    txt = tmp_path / "a.py"
    txt.write_text("x=1\ny=2\n")
    assert is_binary(txt) is False
    assert count_lines(txt) == 2


def test_oversize_file_not_fully_read(tmp_path, monkeypatch):
    # Shrink the cap so we can prove the reader stops at MAX_READ_BYTES.
    monkeypatch.setattr(fsutil, "MAX_READ_BYTES", 1024)

    big = tmp_path / "big.py"
    # 5000 newline bytes; far more than the 1024-byte cap.
    big.write_bytes(b"\n" * 5000)

    counted = count_lines(big)
    assert counted <= 1024  # only the capped prefix was read
    assert counted > 0  # but it did read *something*
