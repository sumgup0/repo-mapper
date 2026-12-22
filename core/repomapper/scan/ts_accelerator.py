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
import unicodedata
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any, NamedTuple

from .secrets import redact

# Lowest version accepted and lowest refused, as (major, minor). tree-sitter has
# broken its Python API in minor releases, so only the minor versions the test
# suite runs against are used (R2).
_TESTED_VERSIONS = {
    "tree-sitter": ((0, 26), (0, 28)),
    "tree-sitter-typescript": ((0, 23), (0, 24)),
}

_MAX_SPECIFIER_LENGTH = 200

# Prefixes that runtimes and build tools use for modules. A specifier with any
# other one is treated as a URL: a list of URL schemes to refuse would have to
# know every spelling, such as https:user:password@host without slashes.
# Letters that print as blank space, and the character invalid UTF-8 turns into.
_INVISIBLE_LETTERS = frozenset("\u115f\u1160\u3164\uffa0\u2800\ufffd")

_MODULE_SCHEMES = frozenset({"astro", "bun", "cloudflare", "deno", "jsr", "node", "npm", "virtual"})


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


def is_plain_specifier(specifier: str) -> bool:
    """R20. Whether a specifier looks like a path or a name and may go into the
    map. It is a string in the source, so it can hold any text.

    Characters are allowed, not refused: printable ASCII except space, backslash,
    quotes and angle brackets, and outside ASCII only letters and digits. That
    keeps out escapes, markup, and invisible or text-reversing characters that
    could make one path look like another. A URL can carry credentials or a whole
    program, so a colon is accepted only after a known module prefix, and nothing
    the secret scanner recognizes is let through.
    """
    scheme, colon, rest = specifier.partition(":")
    return (
        0 < len(specifier) <= _MAX_SPECIFIER_LENGTH
        and all(map(_is_plain_character, specifier))
        and "//" not in specifier
        and (not colon or (scheme in _MODULE_SCHEMES and ":" not in rest))
        and not redact(specifier)[1]
    )


def is_plain_name(name: Any) -> bool:
    """Whether an exported name may go into the map: an identifier of at most
    200 characters, made of ASCII letters, digits, ``_`` and ``$`` or of
    letters and digits outside ASCII, not starting with a digit, and nothing
    the secret scanner recognizes. The parser keeps an escape such as
    ``\\u0061`` as written, so an escaped name is never plain."""
    return (
        isinstance(name, str)
        and 0 < len(name) <= _MAX_SPECIFIER_LENGTH
        and not name[0].isdigit()
        and all(map(_is_name_character, name))
        and not redact(name)[1]
    )


def _is_name_character(character: str) -> bool:
    if character.isascii():
        return character.isalnum() or character in "_$"
    return unicodedata.category(character)[0] in "LN" and character not in _INVISIBLE_LETTERS


def _is_plain_character(character: str) -> bool:
    if character.isascii():
        return character.isprintable() and character not in " \\'\"`<>"
    return unicodedata.category(character)[0] in "LN" and character not in _INVISIBLE_LETTERS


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
        self._limit = _ProcessMemoryLimit(memory_bytes)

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


def memory_limit_supported() -> bool:
    """Whether this platform can cap a child process's memory: a job object on
    Windows, an address-space limit on Linux. macOS does not enforce the latter."""
    return sys.platform == "win32" or sys.platform.startswith("linux")


class _ProcessMemoryLimit:
    """Caps the memory of each process handed to it."""

    def __init__(self, memory_bytes: int):
        self.memory_bytes = memory_bytes
        self._job: Any = None

    def popen_arguments(self) -> dict[str, Any]:
        if sys.platform == "win32":
            # Suspended, so that it runs nothing before it is in the job. A venv's
            # python.exe is a launcher that starts the real interpreter as a
            # child, and that child must start inside the job too.
            return {"creationflags": _CREATE_SUSPENDED}
        import resource

        def limit() -> None:
            resource.setrlimit(resource.RLIMIT_AS, (self.memory_bytes, self.memory_bytes))

        return {"preexec_fn": limit}

    def apply(self, process: subprocess.Popen[bytes]) -> None:
        if sys.platform != "win32":
            return  # done by preexec_fn, before the worker runs any code
        if self._job is None:
            self._job = _windows_job(self.memory_bytes)
        _windows_assign(self._job, process.pid)
        _windows_resume(process.pid)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_ulonglong)
            for name in ("Read", "Write", "Other", "ReadTransfer", "WriteTransfer", "OtherTransfer")
        ]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class _ThreadEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
        ]

    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)]
    _kernel32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)]
    _kernel32.OpenThread.restype = wintypes.HANDLE
    _kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.ResumeThread.restype = wintypes.DWORD
    _kernel32.ResumeThread.argtypes = [wintypes.HANDLE]

    _CREATE_SUSPENDED = 0x00000004
    _SNAPSHOT_THREADS = 0x00000004
    _THREAD_SUSPEND_RESUME = 0x0002
    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _JOB_EXTENDED_LIMITS = 9
    _LIMIT_PROCESS_MEMORY = 0x100
    _LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _PROCESS_SET_QUOTA_AND_TERMINATE = 0x0100 | 0x0001

    def _windows_job(memory_bytes: int) -> Any:
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _LIMIT_PROCESS_MEMORY | _LIMIT_KILL_ON_JOB_CLOSE
        limits.ProcessMemoryLimit = memory_bytes
        if not _kernel32.SetInformationJobObject(
            job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        return job

    def _windows_assign(job: Any, pid: int) -> None:
        handle = _kernel32.OpenProcess(_PROCESS_SET_QUOTA_AND_TERMINATE, False, pid)
        if not handle:
            raise OSError(ctypes.get_last_error(), "OpenProcess failed")
        try:
            if not _kernel32.AssignProcessToJobObject(job, handle):
                raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        finally:
            _kernel32.CloseHandle(handle)

    def _windows_resume(pid: int) -> None:
        """Resume the threads of a process started suspended. Popen does not keep
        the main thread's handle, so they are found through a snapshot."""
        snapshot = _kernel32.CreateToolhelp32Snapshot(_SNAPSHOT_THREADS, 0)
        if snapshot in (None, _INVALID_HANDLE):
            raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
        resumed = 0
        try:
            entry = _ThreadEntry()
            entry.dwSize = ctypes.sizeof(entry)
            more = _kernel32.Thread32First(snapshot, ctypes.byref(entry))
            while more:
                if entry.th32OwnerProcessID == pid:
                    thread = _kernel32.OpenThread(_THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                    if thread:
                        try:
                            if _kernel32.ResumeThread(thread) != 0xFFFFFFFF:
                                resumed += 1
                        finally:
                            _kernel32.CloseHandle(thread)
                more = _kernel32.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            _kernel32.CloseHandle(snapshot)
        if not resumed:
            raise OSError("no thread of the worker could be resumed")

else:
    _CREATE_SUSPENDED = 0

    def _windows_resume(pid: int) -> None:
        raise OSError("threads are resumed this way only on Windows")

    def _windows_job(memory_bytes: int) -> Any:
        raise OSError("job objects exist only on Windows")

    def _windows_assign(job: Any, pid: int) -> None:
        raise OSError("job objects exist only on Windows")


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
