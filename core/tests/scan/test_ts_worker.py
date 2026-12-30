"""The parser runs in a separate process with limits, because tree-sitter can be
made to overflow its stack or exhaust memory by a few hundred KB of hostile
TypeScript (measured 2026-12-17). These tests use fake workers, so they run on
every interpreter, with or without tree-sitter."""

from __future__ import annotations

import itertools
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from repomapper.scan import process_memory, ts_accelerator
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
        if source.startswith(b"NESTED"):
            stdout.write(b"[" * 100000 + b"\\n")
            stdout.flush()
            continue
        if source.startswith(b"STRINGLIST"):
            stdout.write(b'{"specifiers": "./abc", "has_errors": false, "exports": [], "exports_left_out": 0}\\n')
            stdout.flush()
            continue
        if source.startswith(b"BADERRORS"):
            stdout.write(b'{"specifiers": [], "has_errors": "yes", "exports": [], "exports_left_out": 0}\\n')
            stdout.flush()
            continue
        if source.startswith(b"GARBAGE"):
            stdout.write(b"not json\\n")
            stdout.flush()
            continue
        if source.startswith(b"EXPORTS"):
            reply = {"specifiers": [], "has_errors": False, "exports": ["ok", "a b"], "exports_left_out": 2}
            stdout.write(json.dumps(reply).encode() + b"\\n")
            stdout.flush()
            continue
        if source.startswith(b"BADEXPORTS"):
            stdout.write(b'{"specifiers": [], "has_errors": false, "exports": "ok", "exports_left_out": 0}\\n')
            stdout.flush()
            continue
        if source.startswith(b"BADCOUNT"):
            stdout.write(b'{"specifiers": [], "has_errors": false, "exports": [], "exports_left_out": true}\\n')
            stdout.flush()
            continue
        reply = {
            "specifiers": [source.decode(), "tsx" if header[4] else "ts"],
            "has_errors": False,
            "exports": [],
            "exports_left_out": 0,
        }
        stdout.write(json.dumps(reply).encode() + b"\\n")
        stdout.flush()
    """
)


@pytest.fixture
def worker(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(_FAKE_WORKER, encoding="utf-8")

    def make(**limits):
        settings = {
            "memory_bytes": 200 * 1024 * 1024,
            "seconds_per_file": 5,
            "max_failures": 3,
            "seconds_total": 600,
            **limits,
        }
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
    # The limit was for the failing file. The next one starts a new worker, and
    # a slow start is not what this test is about.
    extract.seconds_per_file = 60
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
    extract = WorkerExtractor(
        [str(tmp_path / "missing.exe")], memory_bytes=1 << 30, seconds_per_file=5, max_failures=3, seconds_total=600
    )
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


# --- Third review, 2026-12-17 ------------------------------------------------------


def test_slow_files_use_up_a_time_budget_for_the_whole_scan(worker, monkeypatch):
    """M2: files that succeed slowly never count as failures, so without a
    budget a hostile repository could make a scan take hours.

    The extractor reads its clock before and after each file, so this one makes
    every file take 0.4 seconds. With real sleeps the worker's own start-up
    counted too, and a start slower than 0.2 seconds failed the test
    (2026-12-21)."""
    clock = itertools.count(0, 0.4)
    monkeypatch.setattr(ts_accelerator, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    extract = worker(seconds_total=1.0)
    for _ in range(3):
        assert extract(b"./slow", False).specifiers == ["./slow", "ts"]
    with pytest.raises(ExtractionFailed, match=r"^skipped: the typescript parser used its 1 seconds for this scan$"):
        extract(b"./a", False)
    extract.close()


@pytest.mark.parametrize("source", [b"NESTED", b"STRINGLIST", b"BADERRORS"])
def test_reply_of_the_wrong_shape_is_a_worker_failure(worker, source):
    """L5: the worker is ours, but a broken install could still answer badly."""
    extract = worker()
    with pytest.raises(ExtractionFailed, match=r"^the typescript parser failed$"):
        extract(source, False)
    extract.close()


@pytest.mark.parametrize("source", [b"BADEXPORTS", b"BADCOUNT"])
def test_exported_names_of_the_wrong_shape_are_a_worker_failure(worker, source):
    extract = worker()
    with pytest.raises(ExtractionFailed, match=r"^the typescript parser failed$"):
        extract(source, False)
    extract.close()


def test_plain_check_is_applied_to_the_exported_names_the_worker_returns(worker):
    extract = worker()
    found = extract(b"EXPORTS", False)
    assert (list(found.exports), found.exports_left_out) == (["ok"], 3)
    extract.close()


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only")
def test_worker_is_inside_the_memory_limit_from_its_first_instruction(worker, tmp_path):
    """L6: a venv's python.exe is a launcher that starts the real interpreter as a
    child, so the job has to be in place before the launcher runs at all."""
    limit = process_memory.ProcessMemoryLimit(200 * 1024 * 1024)
    assert limit.popen_arguments()["creationflags"] & process_memory._CREATE_SUSPENDED
    extract = worker(memory_bytes=200 * 1024 * 1024)
    with pytest.raises(ExtractionFailed):
        extract(b"ALLOCATE", False)
    assert extract(b"./a", False).specifiers == ["./a", "ts"]  # resumed, not left suspended
    extract.close()


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only")
def test_worker_dies_when_the_scan_is_killed(tmp_path):
    """The job is closed with the scan process, even if it is killed mid-file."""
    script = tmp_path / "fake_worker.py"
    script.write_text(_FAKE_WORKER, encoding="utf-8")
    pid_file = tmp_path / "pid"
    runner = tmp_path / "runner.py"
    runner.write_text(
        textwrap.dedent(
            f"""
            import sys, threading
            sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
            from repomapper.scan.ts_accelerator import WorkerExtractor
            w = WorkerExtractor([sys.executable, {str(script)!r}], memory_bytes=1 << 30, seconds_per_file=60,
                                max_failures=3, seconds_total=600)
            w._running()
            open({str(pid_file)!r}, "w").write(str(w.process.pid))
            w(b"HANG", False)
            """
        ),
        encoding="utf-8",
    )
    scan = subprocess.Popen([sys.executable, str(runner)])
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text():
            break
        time.sleep(0.1)
    worker_pid = int(pid_file.read_text())
    scan.kill()
    scan.wait()
    # Polled, not one fixed wait: Windows ends the job soon after, not at once.
    # The worker itself would hang for 60 seconds.
    for _ in range(100):
        found = subprocess.run(["tasklist", "/FI", f"PID eq {worker_pid}", "/NH"], capture_output=True, text=True)
        if str(worker_pid) not in found.stdout:
            break
        time.sleep(0.1)
    assert str(worker_pid) not in found.stdout
