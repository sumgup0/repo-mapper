from repomapper.scan.languages import detect_language, language_stats


def test_detect():
    assert detect_language("a/b.py") == "python"
    assert detect_language("x.tsx") == "typescript"
    assert detect_language("Makefile") == "make"


def test_stats(tmp_path):
    (tmp_path / "a.py").write_text("x=1\ny=2\n")
    (tmp_path / "b.py").write_text("z=3\n")
    assert language_stats(tmp_path, ["a.py", "b.py"])["python"] == {"files": 2, "loc": 3}
