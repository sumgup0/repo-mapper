import subprocess

import pytest
from repomapper.scan.inventory import GitInventoryError, list_files


def _mkrepo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x=1\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("y=2\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("//\n")
    subprocess.run(["git", "add", "a.py", "sub/b.py"], cwd=tmp_path, check=True)  # node_modules untracked
    return tmp_path


def test_lists_tracked_files_sorted(tmp_path):
    root = _mkrepo(tmp_path)
    assert list_files(root) == ["a.py", "sub/b.py"]  # forward slashes, sorted, untracked excluded


def test_unicode_and_space_filename_round_trips(tmp_path):
    """Non-ASCII + space filenames survive ls-files -z decoding verbatim (I1)."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    name = "naïve file.py"
    (tmp_path / name).write_text("x=1\n", encoding="utf-8")
    # Ensure git does not octal-escape the path (would break byte round-trip).
    subprocess.run(["git", "config", "core.quotepath", "false"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", name], cwd=tmp_path, check=True)
    assert list_files(tmp_path) == [name]


def test_git_failure_raises_not_empty(tmp_path):
    """A non-git directory in git mode raises GitInventoryError, never [] (I2)."""
    with pytest.raises(GitInventoryError):
        list_files(tmp_path)  # plain temp dir, no plain_dir=True -> git fails


def test_nested_ignored_dir_excluded_git_mode_parity(tmp_path):
    """Tracked nested ignored dir is pruned in git mode and matches plain mode (I3)."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "node_modules").mkdir()
    (tmp_path / "pkg" / "node_modules" / "x.js").write_text("//\n")
    (tmp_path / "pkg" / "real.py").write_text("y=2\n")
    subprocess.run(
        ["git", "add", "pkg/node_modules/x.js", "pkg/real.py"],
        cwd=tmp_path,
        check=True,
    )  # nested ignored dir is *tracked*, so only the any-segment filter can drop it
    git_result = list_files(tmp_path)
    assert "pkg/node_modules/x.js" not in git_result
    assert "pkg/real.py" in git_result
    # git and plain modes must agree on the same tree.
    assert git_result == list_files(tmp_path, plain_dir=True)


def test_repository_fsmonitor_command_is_not_run_when_listing_files(tmp_path):
    """A scanned repo's own core.fsmonitor must not make git run its command."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _mkrepo(repo)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)
    # git runs the hook from the worktree root, so ../MARKER lands in tmp_path.
    subprocess.run(["git", "config", "core.fsmonitor", "echo ran > ../MARKER; false"], cwd=repo, check=True)

    assert list_files(repo) == ["a.py", "sub/b.py"]
    assert not (tmp_path / "MARKER").exists()


def test_missing_git_on_path_raises_git_inventory_error_naming_git(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    _mkrepo(root)
    empty = tmp_path / "empty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    with pytest.raises(GitInventoryError) as excinfo:
        list_files(root)
    assert "git" in str(excinfo.value)
