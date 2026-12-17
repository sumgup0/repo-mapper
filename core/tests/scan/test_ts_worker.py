"""The parser runs in a separate process with limits, because tree-sitter can be
made to overflow its stack or exhaust memory by a few hundred KB of hostile
TypeScript (measured 2026-12-17). These tests use fake workers, so they run on
every interpreter, with or without tree-sitter."""

from __future__ import annotations

import sys
import textwrap

import pytest
from repomapper.scan import ts_accelerator
from repomapper.scan.ts_accelerator import Extraction, ExtractionFailed, WorkerExtractor

# Speaks the worker protocol. The first bytes of each source pick its behavior.
_FAKE_WORKER = textwrap.dedent(
    """
    import json, os, sys, time
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    print("started", file=sys.stderr, flush=True)
    while True:
        header = stdin.read(5)
        if len(header) < 5:
            break
        source = stdin.read(int.from_bytes(header[:4], "big"))
        if source.startswith(b"CRASH"):
            os._exit(3)
        if source.startswith(b"HANG"):
            time.sleep(60)
        if source.startswith(b"ALLOCATE"):
            hoard = bytearray(600 * 1024 * 1024)
            hoard[::4096] = b"x" * len(hoard[::4096])
        if source.startswith(b"GARBAGE"):
            stdout.write(b"not json\\n")
            stdout.flush()
            continue
        reply = {"specifiers": [source.decode(), "tsx" if header[4] else "ts"], "has_errors": False}
        stdout.write(json.dumps(reply).encode() + b"\\n")
        stdout.flush()
    """
)


@pytest.fixture
def worker(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(_FAKE_WORKER, encoding="utf-8")

    def make(**limits):
        settings = {"memory_bytes": 200 * 1024 * 1024, "seconds_per_file": 5, "max_failures": 3, **limits}
        return WorkerExtractor([sys.executable, str(script)], **settings)

    return make


def test_files_are_extracted_by_the_worker(worker):
    extract = worker()
    assert extract(b"./a", False) == Extraction(["./a", "ts"], 0, False)
    assert extract(b"./b", True) == Extraction(["./b", "tsx"], 0, False)
    extract.close()


def test_plain_check_is_applied_to_what_the_worker_returns(worker):
    extract = worker()
    assert extract(b"https://user:secret@host/x.js", False) == Extraction(["ts"], 1, False)
    extract.close()


@pytest.mark.parametrize(
    ("source", "seconds", "reason"),
    [
        (b"CRASH", 5, "the typescript parser failed"),
        (b"GARBAGE", 5, "the typescript parser failed"),
        (b"HANG", 1, "the typescript parser took longer than 1 seconds"),
        (b"ALLOCATE", 5, "the typescript parser failed"),
    ],
    ids=["crash", "bad reply", "timeout", "memory limit"],
)
def test_failing_file_is_reported_and_the_next_one_still_works(worker, source, seconds, reason):
    extract = worker(seconds_per_file=seconds)
    with pytest.raises(ExtractionFailed, match=f"^{reason}$"):
        extract(source, False)
    assert extract(b"./after", False) == Extraction(["./after", "ts"], 0, False)
    extract.close()


def test_repeated_failures_stop_the_parser_for_the_rest_of_the_scan(worker):
    extract = worker(max_failures=2)
    for _ in range(2):
        with pytest.raises(ExtractionFailed):
            extract(b"CRASH", False)
    with pytest.raises(ExtractionFailed, match=r"^skipped after 2 failures of the typescript parser$"):
        extract(b"./fine", False)
    extract.close()


def test_worker_that_cannot_start_fails_cleanly(tmp_path):
    extract = WorkerExtractor([str(tmp_path / "missing.exe")], memory_bytes=1 << 30, seconds_per_file=5, max_failures=3)
    with pytest.raises(ExtractionFailed, match=r"^the typescript parser failed$"):
        extract(b"./a", False)
    extract.close()


def test_closed_extractor_leaves_no_process(worker):
    extract = worker()
    extract(b"./a", False)
    process = extract.process
    extract.close()
    assert process is not None
    assert process.poll() is not None


@pytest.mark.parametrize("platform", ["darwin", "freebsd13", "cygwin"])
def test_platform_without_a_memory_limit_gets_no_parser(monkeypatch, platform):
    monkeypatch.setattr(ts_accelerator.sys, "platform", platform)
    accelerator, reason = ts_accelerator.detect_ts_accelerator()
    assert (accelerator, reason) == (None, f"not used on {platform}, which cannot limit the parser's memory")
