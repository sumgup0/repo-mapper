import os
import subprocess

import pytest
from repomapper.scan.inventory import GitInventoryError, list_files, list_files_checked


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


# --- names the scan must not open: links, directories, paths outside the root ---

REFUSED_WARNING = "path(s) left out of the scan: not a regular file inside the scanned directory"
NO_TRACKED_WARNING = (
    "git lists no tracked files in this directory; if it is not under version control yet, pass --plain-dir"
)


def _install_fake_ls_files(monkeypatch, names):
    """Make git mode read ``names`` as the output of ``git ls-files -z``."""
    from repomapper.scan import inventory

    stdout = b"".join(name.encode("utf-8", "surrogateescape") + b"\x00" for name in names)

    def fake_run_git(root, args, **kwargs):
        return subprocess.CompletedProcess(["git", *args], 0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(inventory, "run_git", fake_run_git)


def _symlink_or_skip(link, target, *, target_is_directory=False):
    try:
        os.symlink(target, link, target_is_directory=target_is_directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symbolic links here: {exc}")


def _commit_all(repo):
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)


def test_git_names_that_are_absolute_drive_qualified_or_hold_dot_segments_are_refused_and_counted(
    tmp_path, monkeypatch
):
    root = tmp_path / "repo"
    (root / "sub").mkdir(parents=True)
    (root / "ok.py").write_text("x=1\n")
    (root / "sub" / "ok.py").write_text("x=1\n")
    (tmp_path / "outside.txt").write_text("secret\n")
    bad = ["../outside.txt", "/etc/passwd", "C:/x.txt", "a//b.py", "a/./b.py", "a/../b.py"]
    _install_fake_ls_files(monkeypatch, ["ok.py", *bad, "sub/ok.py"])

    files, warnings = list_files_checked(root)

    assert files == ["ok.py", "sub/ok.py"]
    assert [str(w) for w in warnings] == [f"6 {REFUSED_WARNING}"]
    assert list_files(root) == ["ok.py", "sub/ok.py"]


@pytest.mark.skipif(os.name == "nt", reason="a backslash is a separator on Windows")
def test_on_posix_a_git_name_with_backslashes_is_kept_verbatim_not_rewritten_into_a_parent_path(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    name = "..\\..\\x.txt"
    (root / name).write_text("x\n")
    _install_fake_ls_files(monkeypatch, [name])

    files, warnings = list_files_checked(root)

    assert files == [name]
    assert "../../x.txt" not in files
    assert warnings == []


@pytest.mark.skipif(os.name != "nt", reason="backslashes are only separators on Windows")
def test_on_windows_a_git_name_with_backslashes_is_normalized_to_forward_slashes(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "ok.py").write_text("x=1\n")
    _install_fake_ls_files(monkeypatch, ["sub\\ok.py"])

    assert list_files_checked(root) == (["sub/ok.py"], [])


def test_a_tracked_file_deleted_from_the_working_tree_is_still_listed_without_a_warning(tmp_path):
    root = _mkrepo(tmp_path)
    (root / "sub" / "b.py").unlink()

    assert list_files_checked(root) == (["a.py", "sub/b.py"], [])


def test_a_directory_listed_by_git_like_a_submodule_entry_is_refused_and_counted(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "module").mkdir(parents=True)
    (root / "a.py").write_text("x=1\n")
    _install_fake_ls_files(monkeypatch, ["a.py", "module"])

    files, warnings = list_files_checked(root)
    assert (files, [str(w) for w in warnings]) == (["a.py"], [f"1 {REFUSED_WARNING}"])


def test_an_ordinary_repository_and_plain_directory_give_their_files_and_no_warnings(tmp_path):
    root = _mkrepo(tmp_path)

    assert list_files_checked(root) == (["a.py", "sub/b.py"], [])
    assert list_files_checked(root, plain_dir=True) == (["a.py", "sub/b.py"], [])


def test_a_fresh_repository_with_nothing_tracked_warns_that_git_lists_no_files(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x=1\n")

    files, warnings = list_files_checked(tmp_path)
    assert (files, [str(w) for w in warnings]) == ([], [NO_TRACKED_WARNING])


def test_plain_mode_does_not_list_a_file_link_to_a_file_outside_the_root(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("x=1\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    _symlink_or_skip(root / "requirements.txt", outside)

    files, warnings = list_files_checked(root, plain_dir=True)
    assert (files, [str(w) for w in warnings]) == (["a.py"], [f"1 {REFUSED_WARNING}"])


def test_plain_mode_does_not_walk_into_a_directory_link_to_an_outside_directory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("x=1\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "package.json").write_text("{}\n")
    _symlink_or_skip(root / "linked", outside, target_is_directory=True)

    files, warnings = list_files_checked(root, plain_dir=True)

    assert files == ["a.py"]
    # The link is pruned from the walk (no file to count) or listed and refused (counted once).
    assert [str(w) for w in warnings] in ([], [f"1 {REFUSED_WARNING}"])


def test_git_mode_does_not_list_a_committed_symlink_named_requirements_txt_pointing_outside(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "core.symlinks", "true"], cwd=repo, check=True)
    (repo / "a.py").write_text("x=1\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    _symlink_or_skip(repo / "requirements.txt", outside)
    _commit_all(repo)

    files, warnings = list_files_checked(repo)
    assert (files, [str(w) for w in warnings]) == (["a.py"], [f"1 {REFUSED_WARNING}"])


@pytest.mark.skipif(os.name != "nt", reason="directory junctions exist on Windows only")
def test_plain_mode_does_not_walk_into_a_windows_junction_to_an_outside_directory(tmp_path):
    root = tmp_path / "repo"
    (root / "sub").mkdir(parents=True)
    (root / "a.py").write_text("x=1\n")
    (root / "sub" / "b.py").write_text("y=2\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "package.json").write_text("{}\n")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "linked"), str(outside)], check=True, capture_output=True)

    files = list_files(root, plain_dir=True)

    assert "linked/package.json" not in files
    assert files == ["a.py", "sub/b.py"]
    # The folder that was not entered is counted, so the map says something was left out.
    assert [str(w) for w in list_files_checked(root, plain_dir=True)[1]] == [f"1 {REFUSED_WARNING}"]


def test_containment_resolves_each_parent_directory_once_not_once_per_file(tmp_path, monkeypatch):
    from repomapper.scan import inventory

    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    names = [f"pkg/f{i}.py" for i in range(2000)]
    for name in names:
        (root / name).write_text("")
    _install_fake_ls_files(monkeypatch, names)
    real_realpath = os.path.realpath
    calls: list[str] = []

    def counting_realpath(path, *args, **kwargs):
        calls.append(os.fspath(path))
        return real_realpath(path, *args, **kwargs)

    monkeypatch.setattr(inventory.os.path, "realpath", counting_realpath)

    files, warnings = list_files_checked(root)

    assert len(files) == 2000
    assert warnings == []
    assert len([c for c in calls if os.path.basename(os.path.normpath(c)) == "pkg"]) == 1
    assert len(calls) <= 2  # the pkg directory plus the root
