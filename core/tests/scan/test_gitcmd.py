"""Tests for ``repomapper.scan.gitcmd``: how the scanner finds and runs git.

No fake git file created here is ever executed: lookup tests only compare
paths, and the ``run_git`` tests replace ``subprocess.run`` with a recorder.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from repomapper.scan import gitcmd
from repomapper.scan.gitcmd import GitNotFoundError, find_git, run_git

_GIT_NAME = "git.exe" if os.name == "nt" else "git"


def _fake_git(directory: Path, name: str = _GIT_NAME) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / name
    candidate.write_bytes(b"")
    if os.name != "nt":
        candidate.chmod(0o755)
    return candidate


def _same_file(found: str, expected: Path) -> bool:
    return Path(found).resolve() == expected.resolve()


def test_find_git_returns_the_git_from_a_trusted_path_directory(tmp_path, monkeypatch):
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "trusted"))

    found = find_git(root)

    assert os.path.isabs(found)
    assert _same_file(found, trusted_git)


def test_find_git_honours_an_absolute_path_entry_that_is_the_current_directory(tmp_path, monkeypatch):
    # PATH is the user's own setting. Only the implicit search of the current
    # directory (empty and relative entries, below) and the scan root are refused.
    cwd_dir = tmp_path / "cwd_dir"
    cwd_git = _fake_git(cwd_dir)
    _fake_git(tmp_path / "trusted")
    other_root = tmp_path / "other_root"
    other_root.mkdir()
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setenv("PATH", os.pathsep.join([str(cwd_dir), str(tmp_path / "trusted")]))

    assert _same_file(find_git(other_root), cwd_git)


def test_find_git_never_chooses_a_git_file_inside_the_scan_root_even_when_first_on_path(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _fake_git(root)
    trusted_git = _fake_git(tmp_path / "trusted")
    monkeypatch.setenv("PATH", os.pathsep.join([str(root), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_never_chooses_a_git_file_in_a_subdirectory_of_the_scan_root(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _fake_git(root / "tools" / "bin")
    trusted_git = _fake_git(tmp_path / "trusted")
    monkeypatch.setenv("PATH", os.pathsep.join([str(root / "tools" / "bin"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def _link_or_skip(link: Path, target: Path, *, directory: bool = False) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError:
        pytest.skip("this account cannot create symbolic links")


def test_find_git_never_chooses_a_link_in_the_scan_root_that_points_at_a_program_outside_it(tmp_path, monkeypatch):
    # The scanned repository can commit the link; where it points is a program
    # the repository picked, to be run with git's arguments.
    outside_program = _fake_git(tmp_path / "elsewhere", "some-program")
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    _link_or_skip(root / "bin" / _GIT_NAME, outside_program)
    monkeypatch.setenv("PATH", os.pathsep.join([str(root / "bin"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_never_chooses_a_git_reached_through_a_link_that_leads_into_the_scan_root(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _fake_git(root / "tools")
    trusted_git = _fake_git(tmp_path / "trusted")
    _link_or_skip(tmp_path / "shortcut", root / "tools", directory=True)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "shortcut"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_never_chooses_an_outside_program_through_a_root_alias_and_a_link_in_the_root(tmp_path, monkeypatch):
    # PATH spells the root through a link, and the git file there is a link
    # the repository owns: neither the written path nor the resolved one is
    # inside the root, but the path passes through it.
    outside_program = _fake_git(tmp_path / "elsewhere", "some-program")
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    _link_or_skip(root / "bin" / _GIT_NAME, outside_program)
    _link_or_skip(tmp_path / "alias", root, directory=True)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "alias" / "bin"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_never_chooses_a_git_reached_through_the_root_and_out_again_by_its_links(tmp_path, monkeypatch):
    # The directory holding git is outside the root, but the repository
    # chose it: PATH enters the root by one link and leaves by one inside it.
    _fake_git(tmp_path / "elsewhere")
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    _link_or_skip(root / "out", tmp_path / "elsewhere", directory=True)
    _link_or_skip(tmp_path / "alias", root, directory=True)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "alias" / "out"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_never_chooses_an_outside_program_through_a_link_to_a_folder_of_the_root(tmp_path, monkeypatch):
    # PATH names a link to a folder inside the root, not to the root itself,
    # and the git file there is a link the repository owns.
    outside_program = _fake_git(tmp_path / "elsewhere", "some-program")
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    _link_or_skip(root / "bin" / _GIT_NAME, outside_program)
    _link_or_skip(tmp_path / "shortcut", root / "bin", directory=True)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "shortcut"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_never_chooses_a_git_through_a_link_to_a_folder_of_the_root_and_out_again(tmp_path, monkeypatch):
    _fake_git(tmp_path / "elsewhere")
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    _link_or_skip(root / "bin" / "sub", tmp_path / "elsewhere", directory=True)
    _link_or_skip(tmp_path / "shortcut", root / "bin", directory=True)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "shortcut" / "sub"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_find_git_skips_relative_and_empty_path_entries(tmp_path, monkeypatch):
    cwd_dir = tmp_path / "cwd_dir"
    _fake_git(cwd_dir)
    trusted_git = _fake_git(tmp_path / "trusted")
    other_root = tmp_path / "other_root"
    other_root.mkdir()
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", str(tmp_path / "trusted")]))

    assert _same_file(find_git(other_root), trusted_git)


def test_find_git_raises_git_not_found_when_no_path_entry_qualifies(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    root = tmp_path / "root"
    _fake_git(root)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", str(empty), str(root)]))

    with pytest.raises(GitNotFoundError):
        find_git(root)


@pytest.mark.skipif(os.name != "nt", reason="cmd/bat wrappers only exist on Windows")
def test_find_git_does_not_accept_a_cmd_or_bat_wrapper_on_windows(tmp_path, monkeypatch):
    wrappers = tmp_path / "wrappers"
    _fake_git(wrappers, "git.cmd")
    _fake_git(wrappers, "git.bat")
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("PATH", str(wrappers))

    with pytest.raises(GitNotFoundError):
        find_git(root)


class _RecordingRun:
    """Stands in for subprocess.run and records the argv it was given."""

    def __init__(self) -> None:
        self.argv: list[str] = []
        self.kwargs: dict[str, Any] = {}

    def __call__(self, argv: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        self.argv = list(argv)
        self.kwargs = kwargs
        return subprocess.CompletedProcess(self.argv, 0, b"", b"")


def test_run_git_passes_an_absolute_git_and_disables_fsmonitor_before_dash_c(tmp_path, monkeypatch):
    trusted_git = _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "trusted"))
    recorder = _RecordingRun()
    monkeypatch.setattr(gitcmd.subprocess, "run", recorder)

    run_git(root, ["ls-files", "-z"], timeout=30)

    argv = recorder.argv
    assert os.path.isabs(argv[0])
    assert _same_file(argv[0], trusted_git)
    assert argv[1:3] == ["-c", "core.fsmonitor=false"]
    assert argv[3:] == ["-C", str(root), "ls-files", "-z"]
    assert recorder.kwargs.get("timeout") == 30
    assert recorder.kwargs.get("capture_output") is True


def test_run_git_outside_the_repo_runs_only_the_given_arguments(tmp_path, monkeypatch):
    _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "trusted"))
    recorder = _RecordingRun()
    monkeypatch.setattr(gitcmd.subprocess, "run", recorder)

    run_git(root, ["--version"], in_repo=False)

    assert recorder.argv == [find_git(root), "--version"]


def test_find_git_never_chooses_a_git_elsewhere_in_the_repository_that_holds_the_scan_root(tmp_path, monkeypatch):
    # Scanning a subdirectory does not make the rest of that repository
    # trusted: git treats the enclosing worktree as the repository.
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    _fake_git(repository / "bin")
    scan_root = repository / "packages" / "app"
    scan_root.mkdir(parents=True)
    trusted_git = _fake_git(tmp_path / "trusted")
    monkeypatch.setenv("PATH", os.pathsep.join([str(repository / "bin"), str(tmp_path / "trusted")]))

    assert _same_file(find_git(scan_root), trusted_git)


def test_find_git_only_widens_the_refusal_to_the_nearest_enclosing_repository(tmp_path, monkeypatch):
    # A home directory that is itself a repository (dotfiles) must not make
    # every git below it unusable when the scan root is its own repository.
    home = tmp_path / "home"
    (home / ".git").mkdir(parents=True)
    home_git = _fake_git(home / "tools")
    scan_root = home / "projects" / "app"
    (scan_root / ".git").mkdir(parents=True)
    monkeypatch.setenv("PATH", str(home / "tools"))

    assert _same_file(find_git(scan_root), home_git)


def test_find_git_compares_directories_by_identity_not_by_spelling(tmp_path, monkeypatch):
    # On a case-insensitive file system the scan root can be spelled in
    # another case on PATH; where case matters this path does not exist and
    # the entry is simply skipped. Either way the root's git is not chosen.
    root = tmp_path / "root"
    _fake_git(root / "bin")
    trusted_git = _fake_git(tmp_path / "trusted")
    respelled = tmp_path / "ROOT" / "bin"
    monkeypatch.setenv("PATH", os.pathsep.join([str(respelled), str(tmp_path / "trusted")]))

    assert _same_file(find_git(root), trusted_git)


def test_run_git_in_a_repository_forbids_fetching_and_every_transport(tmp_path, monkeypatch):
    # Repository config can make git fetch a missing object on its own, and a
    # fetch runs the programs that config names for the transport.
    _fake_git(tmp_path / "trusted")
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "trusted"))
    monkeypatch.setenv("KEPT_FROM_THE_CALLER", "yes")
    recorder = _RecordingRun()
    monkeypatch.setattr(gitcmd.subprocess, "run", recorder)

    run_git(root, ["ls-files", "-z"])

    env = recorder.kwargs["env"]
    assert env["GIT_NO_LAZY_FETCH"] == "1"
    assert env["GIT_ALLOW_PROTOCOL"] == "none"
    assert env["KEPT_FROM_THE_CALLER"] == "yes"
    assert "GIT_NO_LAZY_FETCH" not in os.environ
