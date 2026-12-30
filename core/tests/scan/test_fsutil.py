from repomapper.scan import fsutil
from repomapper.scan.fsutil import count_lines, is_binary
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


def test_read_capped_returns_one_byte_past_the_limit_so_a_cut_off_file_shows(tmp_path):
    (tmp_path / "fits.txt").write_bytes(b"abcd")
    (tmp_path / "long.txt").write_bytes(b"abcdefgh")

    assert fsutil.read_capped(tmp_path / "fits.txt", 4) == b"abcd"
    assert fsutil.read_capped(tmp_path / "long.txt", 4) == b"abcde"


def test_a_binary_or_missing_file_reads_as_none_through_every_reader(tmp_path):
    (tmp_path / "bin.dat").write_bytes(b"a\x00b")

    for reader in (fsutil.read_capped, fsutil.read_text, fsutil.read_whole_text):
        assert reader(tmp_path / "bin.dat", 100) is None
        assert reader(tmp_path / "missing.txt", 100) is None
        assert reader(tmp_path, 100) is None  # a directory


def test_read_text_cuts_a_long_file_off_at_the_limit(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"abcdefgh")

    assert fsutil.read_text(tmp_path / "a.txt", 4) == "abcd"
    assert fsutil.read_text(tmp_path / "a.txt", 8) == "abcdefgh"


def test_read_whole_text_refuses_a_file_longer_than_the_limit(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"abcdefgh")

    assert fsutil.read_whole_text(tmp_path / "a.txt", 7) is None
    assert fsutil.read_whole_text(tmp_path / "a.txt", 8) == "abcdefgh"


def test_bytes_that_are_not_utf8_are_replaced_and_a_byte_order_mark_is_kept(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"\xef\xbb\xbfa\xff")

    assert fsutil.read_text(tmp_path / "a.txt", 100) == "\ufeffa\ufffd"
    assert fsutil.read_whole_text(tmp_path / "a.txt", 100) == "\ufeffa\ufffd"
