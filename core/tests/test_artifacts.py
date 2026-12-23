"""Tests for ``repomapper.artifacts``: output files are written only where no
link planted by a scanned repository can redirect them."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from repomapper.artifacts import ArtifactError, refuse_link, write_text_artifact


def _symlink_dir(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as exc:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link here ({exc})")


def _symlink_file(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError as exc:
        pytest.skip(f"cannot create a symbolic link here ({exc})")


def _junction(target: Path, link: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


_DIR_LINKERS: list[Callable[[Path, Path], None]] = [_symlink_dir]
_DIR_LINK_IDS = ["symlink"]
if os.name == "nt":
    _DIR_LINKERS.append(_junction)
    _DIR_LINK_IDS.append("junction")


def _target_dir(tmp_path: Path) -> Path:
    target = tmp_path / "elsewhere"
    target.mkdir()
    return target


def _work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


def test_writes_under_new_nested_directories_with_one_final_unix_newline(tmp_path, monkeypatch):
    work = _work_dir(tmp_path, monkeypatch)

    write_text_artifact(Path("artifacts") / "repo-guide" / "x" / "out.json", "a\nb")

    assert (work / "artifacts" / "repo-guide" / "x" / "out.json").read_bytes() == b"a\nb\n"


def test_text_that_already_ends_in_a_newline_gets_no_second_one(tmp_path, monkeypatch):
    work = _work_dir(tmp_path, monkeypatch)

    write_text_artifact(Path("out.txt"), "line\n")

    assert (work / "out.txt").read_bytes() == b"line\n"


def test_an_existing_directory_at_the_file_path_is_an_artifact_error_naming_the_path(tmp_path, monkeypatch):
    work = _work_dir(tmp_path, monkeypatch)
    (work / "out.json").mkdir()

    with pytest.raises(ArtifactError) as info:
        write_text_artifact(Path("out.json"), "x")

    assert type(info.value) is ArtifactError
    assert "out.json" in str(info.value)


def test_a_regular_file_in_the_middle_of_the_path_is_an_artifact_error(tmp_path, monkeypatch):
    work = _work_dir(tmp_path, monkeypatch)
    (work / "artifacts").write_text("not a directory", encoding="utf-8")

    with pytest.raises(ArtifactError):
        write_text_artifact(Path("artifacts") / "run" / "out.json", "x")


@pytest.mark.parametrize("make_link", _DIR_LINKERS, ids=_DIR_LINK_IDS)
def test_a_link_at_the_first_component_is_refused_and_nothing_lands_at_its_target(tmp_path, monkeypatch, make_link):
    work = _work_dir(tmp_path, monkeypatch)
    target = _target_dir(tmp_path)
    make_link(target, work / "artifacts")

    with pytest.raises(ArtifactError) as info:
        write_text_artifact(Path("artifacts") / "repo-guide" / "run" / "out.json", "x")

    assert "is a link" in str(info.value)
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("make_link", _DIR_LINKERS, ids=_DIR_LINK_IDS)
def test_a_link_at_a_middle_component_is_refused_and_nothing_lands_at_its_target(tmp_path, monkeypatch, make_link):
    work = _work_dir(tmp_path, monkeypatch)
    target = _target_dir(tmp_path)
    (work / "artifacts" / "repo-guide").mkdir(parents=True)
    make_link(target, work / "artifacts" / "repo-guide" / "run")

    with pytest.raises(ArtifactError) as info:
        write_text_artifact(Path("artifacts") / "repo-guide" / "run" / "out.json", "x")

    assert "is a link" in str(info.value)
    assert list(target.iterdir()) == []


def test_a_link_at_the_file_name_is_refused_and_its_target_is_unchanged(tmp_path, monkeypatch):
    work = _work_dir(tmp_path, monkeypatch)
    target = tmp_path / "victim.txt"
    target.write_text("original", encoding="utf-8")
    (work / "run").mkdir()
    _symlink_file(target, work / "run" / "out.json")

    with pytest.raises(ArtifactError) as info:
        write_text_artifact(Path("run") / "out.json", "x")

    assert "is a link" in str(info.value)
    assert target.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("make_link", _DIR_LINKERS, ids=_DIR_LINK_IDS)
def test_a_link_above_the_current_directory_is_the_users_own_and_allowed(tmp_path, monkeypatch, make_link):
    real = _target_dir(tmp_path)
    make_link(real, tmp_path / "via")
    monkeypatch.chdir(tmp_path / "via")

    write_text_artifact(Path("artifacts") / "out.json", "x")

    assert (real / "artifacts" / "out.json").read_bytes() == b"x\n"


@pytest.mark.parametrize("make_link", _DIR_LINKERS, ids=_DIR_LINK_IDS)
def test_a_path_outside_the_current_directory_is_written_when_only_its_ancestors_are_links(
    tmp_path, monkeypatch, make_link
):
    _work_dir(tmp_path, monkeypatch)
    real = _target_dir(tmp_path)
    make_link(real, tmp_path / "via")

    write_text_artifact(tmp_path / "via" / "out.json", "x")

    assert (real / "out.json").read_bytes() == b"x\n"


def test_a_path_outside_the_current_directory_is_refused_when_the_file_name_is_a_link(tmp_path, monkeypatch):
    _work_dir(tmp_path, monkeypatch)
    victim = tmp_path / "victim.txt"
    victim.write_text("original", encoding="utf-8")
    _symlink_file(victim, tmp_path / "out.json")

    with pytest.raises(ArtifactError):
        write_text_artifact(tmp_path / "out.json", "x")

    assert victim.read_text(encoding="utf-8") == "original"


def test_refuse_link_raises_for_a_link(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("x", encoding="utf-8")
    _symlink_file(victim, tmp_path / "link.txt")

    with pytest.raises(ArtifactError) as info:
        refuse_link(tmp_path / "link.txt")

    assert "refusing to read through it" in str(info.value)


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_refuse_link_raises_for_a_junction(tmp_path):
    _junction(_target_dir(tmp_path), tmp_path / "j")

    with pytest.raises(ArtifactError):
        refuse_link(tmp_path / "j")


def test_refuse_link_returns_for_a_regular_file_and_for_a_missing_path(tmp_path):
    regular = tmp_path / "guide.md"
    regular.write_text("x", encoding="utf-8")

    refuse_link(regular)
    refuse_link(tmp_path / "missing.md")
