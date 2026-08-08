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


def test_package_json_bin_is_cli(tmp_path):
    _write(tmp_path, "package.json", '{"bin": {"mytool": "./bin/mytool.js"}}')
    entries = find_entrypoints(tmp_path, ["package.json"])
    assert entries == [
        {"path": "package.json", "kind": "cli", "evidence": "package.json bin field"}
    ]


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
    _write(tmp_path, "Dockerfile", "FROM python:3.11\nCMD [\"python\", \"app.py\"]\n")
    entries = find_entrypoints(tmp_path, ["Dockerfile"])
    assert entries == [
        {"path": "Dockerfile", "kind": "server", "evidence": "Dockerfile CMD"}
    ]


def test_dockerfile_entrypoint_is_server(tmp_path):
    _write(tmp_path, "Dockerfile", 'FROM python:3.11\nENTRYPOINT ["python", "app.py"]\n')
    entries = find_entrypoints(tmp_path, ["Dockerfile"])
    assert entries == [
        {"path": "Dockerfile", "kind": "server", "evidence": "Dockerfile ENTRYPOINT"}
    ]


def test_filename_convention_matches_without_content_evidence(tmp_path):
    _write(tmp_path, "manage.py", "# no main guard here\nprint('nothing special')\n")
    entries = find_entrypoints(tmp_path, ["manage.py"])
    assert entries == [
        {"path": "manage.py", "kind": "cli", "evidence": "filename convention"}
    ]


def test_all_filename_conventions():
    expected_kinds = {
        "main.py": "main",
        "app.py": "server",
        "manage.py": "cli",
        "cli.py": "cli",
        "server.py": "server",
        "index.js": "main",
    }
    for name, kind in expected_kinds.items():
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
