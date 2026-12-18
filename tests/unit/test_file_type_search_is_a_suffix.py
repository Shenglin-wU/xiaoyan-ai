"""「桌面有哪些 pdf 檔」 answered with PdfImagePlugin.py, PdfParser.py, pdfdoc.py.

Two defects, one visible only once the type word stopped being dropped:

  * the search matched "pdf" anywhere in the NAME, so Python source files whose
    names merely contain it were reported as PDFs;
  * the walk was unbounded, so a desktop holding source trees was crawled into
    every site-packages — 53 seconds, 300 hits, mostly not the user's files.

After: 0.4s and 26 real PDFs on the same desktop.
"""

from __future__ import annotations

from app.files import browse


def _tree(tmp_path):
    (tmp_path / "報價單.pdf").write_text("x", encoding="utf-8")
    (tmp_path / "PdfParser.py").write_text("x", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    (tmp_path / "帳表.xlsx").write_text("x", encoding="utf-8")
    near = tmp_path / "案件"
    near.mkdir()
    (near / "合約.pdf").write_text("x", encoding="utf-8")
    deep = near / "附件" / "更深"
    deep.mkdir(parents=True)
    (deep / "深處.pdf").write_text("x", encoding="utf-8")
    return tmp_path


def _names(res):
    return sorted(i["name"] for i in res["items"])


def test_a_type_search_matches_the_suffix_not_the_name(tmp_path):
    res = browse.search_folder(str(_tree(tmp_path)), "pdf", extension="pdf")
    assert "PdfParser.py" not in _names(res), "a .py file is not a PDF"
    assert "報價單.pdf" in _names(res)


def test_one_word_still_covers_both_office_suffixes(tmp_path):
    d = _tree(tmp_path)
    (d / "舊表.xls").write_text("x", encoding="utf-8")
    assert _names(browse.search_folder(str(d), "xls", extension="xls")) == ["帳表.xlsx", "舊表.xls"]


def test_the_walk_stops_at_the_given_depth(tmp_path):
    d = _tree(tmp_path)
    shallow = _names(browse.search_folder(str(d), "pdf", extension="pdf", max_depth=2))
    assert "合約.pdf" in shallow, "one folder in is still 'in' the folder"
    assert "深處.pdf" not in shallow
    deep = _names(browse.search_folder(str(d), "pdf", extension="pdf"))
    assert "深處.pdf" in deep, "unbounded is still available to callers that want it"


def test_a_free_text_search_is_unchanged(tmp_path):
    """Only file types became suffix matches; a keyword still matches the name."""
    d = _tree(tmp_path)
    assert _names(browse.search_folder(str(d), "報")) == ["報價單.pdf"]


def test_the_skill_asks_for_a_suffix_search_when_the_user_names_a_type():
    import inspect

    from app.agent.skills import file_browse

    src = inspect.getsource(file_browse.run)
    assert "extension=query" in src and "max_depth=" in src, (
        "built but not wired is the same as absent")
