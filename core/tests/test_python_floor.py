"""repo-mapper needs Python 3.12 (design decision D8, raised from 3.9 on
2026-12-17): from 3.12 the parser guards its own stack, so hostile source can no
longer crash the process. Older interpreters get one clear message, not a crash
or a traceback halfway through a scan."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_CORE = Path(__file__).resolve().parents[1]
_MESSAGE = "repo-mapper needs Python 3.12 or later; this is Python 3.11.9"


def _run_as(version, code):
    """Run ``code`` with ``sys.version_info`` replaced, as an older Python
    would report it."""
    setup = f"import sys; sys.version_info = {version!r}; sys.path.insert(0, {str(_CORE)!r}); "
    return subprocess.run([sys.executable, "-c", setup + code], capture_output=True, text=True, timeout=60)


def test_importing_on_an_older_python_stops_with_a_message():
    result = _run_as((3, 11, 9, "final", 0), "import repomapper")
    assert result.returncode == 1
    assert result.stderr.strip() == _MESSAGE


@pytest.mark.parametrize("script", ["build_repo_map.py", "check_identifiers.py", "render_html.py"])
def test_every_command_on_an_older_python_prints_only_the_message(script):
    path = str(_CORE / "scripts" / script)
    code = f"import runpy; sys.argv = ['x', '--help']; runpy.run_path({path!r}, run_name='__main__')"
    result = _run_as((3, 11, 9, "final", 0), code)
    assert (result.returncode, result.stderr.strip(), result.stdout) == (1, _MESSAGE, "")


@pytest.mark.parametrize("version", [(3, 12, 0, "final", 0), (3, 14, 2, "final", 0), (4, 0, 0, "alpha", 1)])
def test_supported_pythons_import_quietly(version):
    result = _run_as(version, "import repomapper")
    assert (result.returncode, result.stderr) == (0, "")
