import subprocess

from repomapper.scan import inventory
from repomapper.scan.inventory import list_files


def _mkplaindir(tmp_path):
    """A non-git directory mirroring the git-mode fixture's logical layout."""
    (tmp_path / "a.py").write_text("x=1\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("y=2\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("//\n")
    return tmp_path


def test_plain_mode_never_invokes_git(tmp_path, monkeypatch):
    root = _mkplaindir(tmp_path)

    def _boom(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("plain_dir mode must not invoke subprocess/git")

    # If plain mode touched git via subprocess.run, this would raise.
    monkeypatch.setattr(subprocess, "run", _boom)
    monkeypatch.setattr(inventory.subprocess, "run", _boom)

    result = list_files(root, plain_dir=True)[0]

    # Same logical set git mode would report: node_modules pruned, sorted, POSIX.
    assert result == ["a.py", "sub/b.py"]
