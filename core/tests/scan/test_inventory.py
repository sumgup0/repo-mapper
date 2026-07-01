import subprocess

from repomapper.scan.inventory import list_files


def _mkrepo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x=1\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("y=2\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("//\n")
    subprocess.run(
        ["git", "add", "a.py", "sub/b.py"], cwd=tmp_path, check=True
    )  # node_modules untracked
    return tmp_path


def test_lists_tracked_files_sorted(tmp_path):
    root = _mkrepo(tmp_path)
    assert list_files(root) == ["a.py", "sub/b.py"]  # forward slashes, sorted, untracked excluded
