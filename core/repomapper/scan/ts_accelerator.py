"""Extract TypeScript and JavaScript import specifiers with tree-sitter, when it is installed.

Optional by design (decision D8): a missing or untested install is reported as a
reason instead of raised, and the rest of the scanner never sees a tree-sitter
type. This process never loads tree-sitter at all. It runs in a worker process
under a memory and a time limit (``core/repomapper/worker/ts_worker.py``),
because a hostile file can crash it or exhaust memory in ways no Python code can
catch. Where a specifier leads is decided elsewhere, in ``ts_resolve.py``.

Requirement numbers refer to
https://github.com/sumgup0/repo-mapper/blob/v1.0.3/docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md
"""

from __future__ import annotations

import atexit
import json
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any, NamedTuple

from .plain_text import is_plain_name, is_plain_specifier
from .process_memory import ProcessMemoryLimit, memory_limit_supported

# Lowest version accepted and lowest refused, as (major, minor). tree-sitter has
# broken its Python API in minor releases, so only the minor versions the test
# suite runs against are used (R2).
_TESTED_VERSIONS = {
    "tree-sitter": ((0, 26), (0, 28)),
    "tree-sitter-typescript": ((0, 23), (0, 24)),
}


class Extraction(NamedTuple):
    """The imports of one file, and the names it exports (schema 1.3).

    ``exports`` holds the plain names, in source order; ``exports_left_out``
    counts export statements whose name could not be recorded, plus names that
    are not plain. Both default to nothing, for extractors that record no names.
    """

    specifiers: list[str]
    left_out: int
    has_errors: bool
    exports: tuple[str, ...] = ()
    exports_left_out: int = 0


Extractor = Callable[[bytes, bool], Extraction]


class TsAccelerator(NamedTuple):
    """A working install: its versions, for ``tool_versions``, and a function
    from ``(source, is_tsx)`` to the file's imports."""

    versions: dict[str, str]
    extract: Extractor


def _minor_version(text: Any) -> tuple[int, int] | None:
    match = re.match(r"(\d+)\.(\d+)", text)
    return (int(match.group(1)), int(match.group(2))) if match else None


_WORKER_SCRIPT = Path(__file__).resolve().parents[1] / "worker" / "ts_worker.py"

# Worker limits. A valid 2 MB file needed under 400 MB and 2 seconds; the hostile
# ones measured on 2026-12-17 needed gigabytes or crashed. After this many
# failures a repository is assumed hostile and its other files are skipped, so it
# cannot make a scan take hours.
_WORKER_MEMORY_BYTES = 1024 * 1024 * 1024
_WORKER_SECONDS_PER_FILE = 10
_WORKER_MAX_FAILURES = 3
# Parser time for a whole scan. Files that are slow but succeed are not
# failures: 2 MB of "type T=" took 4 seconds every time (2026-12-17), so
# copies of it could keep a scan busy for hours. 619 real files took under 2.
_WORKER_SECONDS_TOTAL = 300

_FAILED = "the typescript parser failed"


class ExtractionFailed(Exception):
    """The parser did not finish this file. The message says why, for a warning."""


class WorkerExtractor:
    """``extract(source, is_tsx)`` in a separate, limited process.

    One worker serves the whole scan and is replaced when it fails. ``close``
    ends it; it is also ended when this process exits.
    """

    def __init__(
        self,
        command: list[str],
        *,
        memory_bytes: int,
        seconds_per_file: float,
        max_failures: int,
        seconds_total: float,
    ):
        self.command = command
        self.memory_bytes = memory_bytes
        self.seconds_per_file = seconds_per_file
        self.max_failures = max_failures
        self.seconds_total = seconds_total
        self.failures = 0
        self.seconds_used = 0.0
        self.process: subprocess.Popen[bytes] | None = None
        self._limit = ProcessMemoryLimit(memory_bytes)

    def __call__(self, source: bytes, is_tsx: bool) -> Extraction:
        if self.failures >= self.max_failures:
            raise ExtractionFailed(f"skipped after {self.max_failures} failures of the typescript parser")
        if self.seconds_used >= self.seconds_total:
            raise ExtractionFailed(
                f"skipped: the typescript parser used its {self.seconds_total:g} seconds for this scan"
            )
        timed_out = threading.Event()
        started = time.monotonic()
        try:
            process = self._running()
            assert process.stdin is not None and process.stdout is not None

            def stop() -> None:
                timed_out.set()
                process.kill()

            timer = threading.Timer(self.seconds_per_file, stop)
            timer.start()
            try:
                process.stdin.write(len(source).to_bytes(4, "big") + bytes([is_tsx]) + source)
                process.stdin.flush()
                reply = json.loads(process.stdout.readline())
            finally:
                timer.cancel()
                self.seconds_used += time.monotonic() - started
            specifiers, has_errors = reply["specifiers"], reply["has_errors"]
            exports, exports_left_out = reply["exports"], reply["exports_left_out"]
            if not isinstance(specifiers, list) or not all(isinstance(item, str) for item in specifiers):
                raise ValueError("specifiers is not a list of strings")
            if not isinstance(has_errors, bool):
                raise ValueError("has_errors is not a boolean")
            if not isinstance(exports, list) or not all(isinstance(item, str) for item in exports):
                raise ValueError("exports is not a list of strings")
            if type(exports_left_out) is not int or exports_left_out < 0:
                raise ValueError("exports_left_out is not a count")
        # RecursionError: json.loads on a deeply nested reply from a broken worker.
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            self.failures += 1
            self.close()
            seconds = f"{self.seconds_per_file:g}"
            message = f"the typescript parser took longer than {seconds} seconds" if timed_out.is_set() else _FAILED
            raise ExtractionFailed(message) from exc
        plain = [specifier for specifier in specifiers if is_plain_specifier(specifier)]
        names = tuple(name for name in exports if is_plain_name(name))
        unnamed = exports_left_out + len(exports) - len(names)
        return Extraction(plain, len(specifiers) - len(plain), has_errors, names, unnamed)

    def _running(self) -> subprocess.Popen[bytes]:
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **self._limit.popen_arguments(),
            )
            self._limit.apply(self.process)
        return self.process

    def close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for stream in (self.process.stdin, self.process.stdout) if self.process else ():
            if stream is not None:
                stream.close()


def detect_ts_accelerator() -> tuple[TsAccelerator | None, str]:
    """Return ``(accelerator, "")``, or ``(None, reason)`` if it cannot be used."""
    if not memory_limit_supported():
        return None, f"not used on {sys.platform}, which cannot limit the parser's memory"
    versions = {}
    for package, (lowest, refused) in _TESTED_VERSIONS.items():
        try:
            installed = version(package)
            found = _minor_version(installed)
        except Exception:
            # Also a broken install: metadata without a version gives None, and a
            # half-removed one can raise anything while being read.
            return None, "not installed"
        if found is None or not lowest <= found < refused:
            tested = f">={lowest[0]}.{lowest[1]},<{refused[0]}.{refused[1]}"
            return None, f"{package} {installed} is outside the tested range {tested}"
        versions[package.replace("-", "_")] = installed
    try:
        extract = _load_extractor()
    except Exception:
        return None, "could not be loaded"
    return TsAccelerator(versions, extract), ""


def _load_extractor() -> Extractor:
    """Start the worker and check that it parses."""
    extractor = WorkerExtractor(
        [sys.executable, str(_WORKER_SCRIPT)],
        memory_bytes=_WORKER_MEMORY_BYTES,
        seconds_per_file=_WORKER_SECONDS_PER_FILE,
        max_failures=_WORKER_MAX_FAILURES,
        seconds_total=_WORKER_SECONDS_TOTAL,
    )
    atexit.register(extractor.close)
    try:
        extractor(b"", False)
    except ExtractionFailed as exc:
        extractor.close()
        raise OSError("the worker did not start") from exc
    return extractor
