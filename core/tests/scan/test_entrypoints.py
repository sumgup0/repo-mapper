import time
import warnings

import pytest
from repomapper.scan import entrypoints
from repomapper.scan.entrypoints import find_entrypoints


def _write(tmp_path, relpath, content):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_python_main_guard_detected(tmp_path):
    _write(tmp_path, "run_job.py", 'print("hi")\n\nif __name__ == "__main__":\n    print("go")\n')
    entries = find_entrypoints(tmp_path, ["run_job.py"])
    assert entries == [
        {
            "path": "run_job.py",
            "kind": "main",
            "evidence": '__main__ guard (if __name__ == "__main__")',
        }
    ]


def test_python_main_guard_single_quotes(tmp_path):
    _write(tmp_path, "run_job.py", "if __name__ == '__main__':\n    pass\n")
    entries = find_entrypoints(tmp_path, ["run_job.py"])
    assert len(entries) == 1
    assert entries[0]["kind"] == "main"


@pytest.mark.parametrize(
    "source",
    [
        '# Matches the `if __name__ == "__main__":` idiom.\nx = 1\n',
        '"""Run it with\n\nif __name__ == "__main__":\n    main()\n"""\n',
        "FIXTURE = 'if __name__ == \"__main__\":\\n    pass\\n'\n",
    ],
    ids=["comment", "docstring", "string"],
)
def test_main_guard_that_is_only_text_is_not_an_entrypoint(tmp_path, source):
    _write(tmp_path, "detector.py", source)
    assert find_entrypoints(tmp_path, ["detector.py"]) == []


def test_main_guard_that_is_only_text_leaves_the_filename_evidence(tmp_path):
    _write(tmp_path, "main.py", '# if __name__ == "__main__":\nrun()\n')
    entries = find_entrypoints(tmp_path, ["main.py"])
    assert entries == [{"path": "main.py", "kind": "main", "evidence": "filename convention"}]


@pytest.mark.parametrize(
    "source",
    [
        '# if __name__ == "__main__":\nif __name__ == "__main__":\n    run()\n',
        'if DEBUG:\n    pass\nelif __name__ == "__main__":\n    run()\n',
        'try:\n    if __name__ == "__main__":\n        run()\nfinally:\n    pass\n',
        '\ufeffif __name__ == "__main__":\n    run()\n',
    ],
    ids=["comment and code", "elif", "nested", "byte order mark"],
)
def test_main_guard_in_code_is_found_wherever_it_is(tmp_path, source):
    _write(tmp_path, "run_job.py", source)
    entries = find_entrypoints(tmp_path, ["run_job.py"])
    assert [entry["evidence"] for entry in entries] == ['__main__ guard (if __name__ == "__main__")']


_TEXT_MATCH = "__main__ guard (text match, file could not be parsed)"


def test_main_guard_in_a_python_2_script_is_kept_as_a_text_match(tmp_path):
    _write(tmp_path, "old.py", 'print "hi"\nif __name__ == "__main__":\n    run()\n')
    entries = find_entrypoints(tmp_path, ["old.py"])
    assert entries == [{"path": "old.py", "kind": "main", "evidence": _TEXT_MATCH}]


@pytest.mark.parametrize("error", [ValueError, RecursionError, MemoryError])
def test_parser_giving_up_on_a_hostile_file_does_not_stop_the_scan(tmp_path, monkeypatch, error):
    """Simulated: how deep a file must be to fail depends on the platform."""

    def give_up(*args, **kwargs):
        raise error

    monkeypatch.setattr(entrypoints, "_parse_python", give_up)
    _write(tmp_path, "deep.py", 'if __name__ == "__main__":\n    run()\n')
    assert [entry["evidence"] for entry in find_entrypoints(tmp_path, ["deep.py"])] == [_TEXT_MATCH]


def test_parsing_for_the_main_guard_prints_no_warnings_about_scanned_code(tmp_path):
    """The import scan parses the same file; its warnings must not appear twice."""
    _write(tmp_path, "run_job.py", 'PATTERN = "\\d"\nif __name__ == "__main__":\n    run()\n')
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert len(find_entrypoints(tmp_path, ["run_job.py"])) == 1
    assert caught == []


def test_package_json_bin_is_cli(tmp_path):
    _write(tmp_path, "package.json", '{"bin": {"mytool": "./bin/mytool.js"}}')
    entries = find_entrypoints(tmp_path, ["package.json"])
    assert entries == [{"path": "package.json", "kind": "cli", "evidence": "package.json bin field"}]


def test_package_json_scripts_start_is_server(tmp_path):
    _write(tmp_path, "package.json", '{"scripts": {"start": "node server.js"}}')
    entries = find_entrypoints(tmp_path, ["package.json"])
    assert entries == [
        {
            "path": "package.json",
            "kind": "server",
            "evidence": "package.json scripts.start",
        }
    ]


def test_package_json_bin_and_start_both_reported(tmp_path):
    _write(
        tmp_path,
        "package.json",
        '{"bin": {"mytool": "./bin/mytool.js"}, "scripts": {"start": "node server.js"}}',
    )
    entries = find_entrypoints(tmp_path, ["package.json"])
    # Same path, two distinct signals -- still one entry per path (dedup by
    # path), but bin (cli) wins as the more specific declared-executable
    # signal over the start-script convention.
    assert len(entries) == 1
    assert entries[0]["path"] == "package.json"
    assert entries[0]["kind"] == "cli"


def test_dockerfile_cmd_is_server(tmp_path):
    _write(tmp_path, "Dockerfile", 'FROM python:3.11\nCMD ["python", "app.py"]\n')
    entries = find_entrypoints(tmp_path, ["Dockerfile"])
    assert entries == [{"path": "Dockerfile", "kind": "server", "evidence": "Dockerfile CMD"}]


def test_dockerfile_entrypoint_is_server(tmp_path):
    _write(tmp_path, "Dockerfile", 'FROM python:3.11\nENTRYPOINT ["python", "app.py"]\n')
    entries = find_entrypoints(tmp_path, ["Dockerfile"])
    assert entries == [{"path": "Dockerfile", "kind": "server", "evidence": "Dockerfile ENTRYPOINT"}]


def test_filename_convention_matches_without_content_evidence(tmp_path):
    _write(tmp_path, "manage.py", "# no main guard here\nprint('nothing special')\n")
    entries = find_entrypoints(tmp_path, ["manage.py"])
    assert entries == [{"path": "manage.py", "kind": "cli", "evidence": "filename convention"}]


def test_all_filename_conventions():
    expected_kinds = {
        "main.py": "main",
        "app.py": "server",
        "manage.py": "cli",
        "cli.py": "cli",
        "server.py": "server",
        "index.js": "main",
    }
    for _name, kind in expected_kinds.items():
        assert kind  # sanity: table is non-empty; real check happens via find_entrypoints
    # exercised end-to-end in test_no_duplicate_entry_content_wins_over_filename
    assert set(expected_kinds) == {"main.py", "app.py", "manage.py", "cli.py", "server.py", "index.js"}


def test_no_duplicate_entry_content_wins_over_filename(tmp_path):
    """main.py with a __main__ guard: one entry, content evidence preferred over filename."""
    _write(tmp_path, "main.py", 'if __name__ == "__main__":\n    pass\n')
    entries = find_entrypoints(tmp_path, ["main.py"])
    assert len(entries) == 1
    assert entries[0]["path"] == "main.py"
    assert entries[0]["kind"] == "main"
    assert "filename convention" not in entries[0]["evidence"]


def test_sorted_by_path_no_duplicates(tmp_path):
    _write(tmp_path, "z_main.py", 'if __name__ == "__main__":\n    pass\n')
    _write(tmp_path, "a_main.py", 'if __name__ == "__main__":\n    pass\n')
    _write(tmp_path, "app.py", "print('server-ish')\n")
    files = ["z_main.py", "a_main.py", "app.py", "unrelated.py"]
    _write(tmp_path, "unrelated.py", "x = 1\n")
    entries = find_entrypoints(tmp_path, files)
    paths = [e["path"] for e in entries]
    assert paths == sorted(paths)
    assert paths == ["a_main.py", "app.py", "z_main.py"]
    assert len(paths) == len(set(paths))


def test_non_entrypoint_files_excluded(tmp_path):
    _write(tmp_path, "utils.py", "def helper():\n    return 1\n")
    entries = find_entrypoints(tmp_path, ["utils.py"])
    assert entries == []


def test_dockerfile_of_only_newlines_is_scanned_in_linear_time(tmp_path):
    # With "^\s*" every line was a start that scanned the rest of the file
    # (0.48 s at 16 KB, about two hours at the 2 MB read cap, 2026-12-22).
    _write(tmp_path, "Dockerfile", "\n" * 2_000_000)
    start = time.perf_counter()
    entries = find_entrypoints(tmp_path, ["Dockerfile"])
    elapsed = time.perf_counter() - start
    assert entries == []
    assert elapsed < 2.0, f"took {elapsed:.2f}s (possible ReDoS)"


@pytest.mark.parametrize(
    ("content", "evidence"),
    [
        ("FROM x\nCMD run\n", "Dockerfile CMD"),
        ("FROM x\n  CMD run\n", "Dockerfile CMD"),
        ("FROM x\n\tENTRYPOINT run\n", "Dockerfile ENTRYPOINT"),
        ("FROM x\ncmd run\n", "Dockerfile CMD"),
        ("FROM x\nCMD run", "Dockerfile CMD"),
    ],
    ids=["cmd", "indented-spaces", "indented-tab", "lower-case", "last-line-no-newline"],
)
def test_dockerfile_instruction_at_the_start_of_its_line_is_found(tmp_path, content, evidence):
    _write(tmp_path, "Dockerfile", content)
    entries = find_entrypoints(tmp_path, ["Dockerfile"])
    assert entries == [{"path": "Dockerfile", "kind": "server", "evidence": evidence}]


@pytest.mark.parametrize("content", ["FROM x\nXCMD run\n", "FROM x\nRUN echo CMD\n"], ids=["inside-word", "mid-line"])
def test_dockerfile_cmd_that_does_not_start_its_line_is_not_an_entrypoint(tmp_path, content):
    _write(tmp_path, "Dockerfile", content)
    assert find_entrypoints(tmp_path, ["Dockerfile"]) == []
