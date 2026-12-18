"""A name search looks near the folder first and stops in time (live, 2026-11-11).

「打開桌面的小言測試報價單」, with the three files lying ON the Desktop, took three minutes
on a Desktop that also holds code projects: the walk went down the first deep tree
before it looked at the folder it was asked about, and nothing bounded it.
"""

from __future__ import annotations

import pytest

from app.files import browse


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    from app.agent import safety

    monkeypatch.setattr(safety, "is_read_blocked", lambda p: "secret" in str(p))
    (tmp_path / "報價單_王先生.txt").write_text("x", encoding="utf-8")
    (tmp_path / "客戶" / "陳小姐").mkdir(parents=True)
    (tmp_path / "客戶" / "報價單_陳小姐.txt").write_text("x", encoding="utf-8")
    (tmp_path / "客戶" / "陳小姐" / "報價單_舊的.txt").write_text("x", encoding="utf-8")
    deep = tmp_path / "aaa專案" / "src" / "pkg" / "inner"
    deep.mkdir(parents=True)
    (deep / "報價單_程式裡的.txt").write_text("x", encoding="utf-8")
    (tmp_path / "aaa專案" / "node_modules" / "lib").mkdir(parents=True)
    (tmp_path / "aaa專案" / "node_modules" / "lib" / "報價單_套件.txt").write_text("x", encoding="utf-8")
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "報價單_機密.txt").write_text("x", encoding="utf-8")
    (tmp_path / "報價單資料夾").mkdir()
    return tmp_path


def _names(res: dict) -> list[str]:
    return [i["name"] for i in res["items"]]


def test_the_folder_asked_about_is_read_before_anything_under_it(desk):
    found = _names(browse.search_folder(str(desk), "報價單"))
    assert found[0] == "報價單_王先生.txt", "it sorts after 「aaa專案」 and was reached last"
    assert found.index("報價單_陳小姐.txt") < found.index("報價單_舊的.txt") < found.index("報價單_程式裡的.txt")
    assert "報價單_套件.txt" not in found and "報價單_機密.txt" not in found
    assert "報價單資料夾" not in found, "folders only when asked for"


def test_opening_by_name_stops_near_the_first_match(desk):
    """Names that merely hold the words: two levels below the first of them, no further
    (the deep project tree is never walked)."""
    res = browse.search_folder(str(desk), "報價單", include_dirs=True, nearest_only=True)
    assert sorted(_names(res)) == ["報價單_王先生.txt", "報價單_舊的.txt", "報價單_陳小姐.txt", "報價單資料夾"]
    assert res["timed_out"] is False


def test_a_name_that_only_holds_the_words_does_not_hide_the_file_itself(tmp_path, monkeypatch):
    """Review, 2026-11-11: 報價單舊版備份 on the Desktop was the only thing returned, and
    opened, while 客戶/A公司/報價單.xlsx was what the owner meant."""
    from app.agent import safety

    monkeypatch.setattr(safety, "is_read_blocked", lambda p: False)
    (tmp_path / "報價單舊版備份").mkdir()
    (tmp_path / "客戶" / "A公司").mkdir(parents=True)
    (tmp_path / "客戶" / "A公司" / "報價單.xlsx").write_text("x", encoding="utf-8")
    (tmp_path / "客戶" / "A公司" / "更裡面" / "再裡面").mkdir(parents=True)
    (tmp_path / "客戶" / "A公司" / "更裡面" / "再裡面" / "報價單_很深.txt").write_text("x", encoding="utf-8")
    res = browse.search_folder(str(tmp_path), "報價單", include_dirs=True, nearest_only=True)
    assert "報價單.xlsx" in _names(res) and "報價單舊版備份" in _names(res)
    assert "報價單_很深.txt" not in _names(res)          # one level below the name itself, no further


def test_the_blocked_place_check_is_not_made_for_every_entry_looked_at(tmp_path, monkeypatch):
    """Review, 2026-11-11: ~4 ms a call, made for each of 3,000 photos, used up the whole
    time and the file beside them was never reached."""
    from app.agent import safety

    asked = []
    monkeypatch.setattr(safety, "is_read_blocked", lambda p: asked.append(str(p)) or False)
    (tmp_path / "AAA照片").mkdir()
    for i in range(300):
        (tmp_path / "AAA照片" / f"IMG_{i:04d}.jpg").write_text("x", encoding="utf-8")
    (tmp_path / "客戶").mkdir()
    (tmp_path / "客戶" / "報價單.xlsx").write_text("x", encoding="utf-8")
    res = browse.search_folder(str(tmp_path), "報價單")
    assert _names(res) == ["報價單.xlsx"]
    assert len(asked) <= 6, "the folders gone into and the hit, not the 300 photos"


def test_when_the_time_is_up_what_was_found_is_the_answer(desk, monkeypatch):
    import time

    ticks = iter([0.0, 0.0, 100.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks, 100.0))
    res = browse.search_folder(str(desk), "報價單", budget_s=5.0)
    assert res["ok"] and res["timed_out"] and res["truncated"]
    assert _names(res) == ["報價單_王先生.txt"], "the folder itself was read before the time ran out"


def test_depth_and_type_still_mean_what_they_did(desk):
    (desk / "客戶" / "合約.pdf").write_text("x", encoding="utf-8")
    (desk / "pdf說明.txt").write_text("x", encoding="utf-8")
    assert _names(browse.search_folder(str(desk), "報價單", max_depth=0)) == ["報價單_王先生.txt"]
    assert _names(browse.search_folder(str(desk), "pdf", extension="pdf")) == ["合約.pdf"]


def test_the_listing_says_when_it_stopped_early():
    from app.agent.skills import file_browse

    text = file_browse._list_envelope(
        {"ok": True, "root": "C:\\Users\\me\\Desktop", "query": "報價單", "mode": "search", "count": 1,
         "truncated": True, "timed_out": True,
         "items": [{"name": "報價單.txt", "path": "C:\\Users\\me\\Desktop\\報價單.txt", "is_dir": False}]},
        "報價單", "c-timed")["friendly_message"]
    assert "先找了靠近上層的地方" in text and "先列出前" not in text


def test_the_word_a_name_must_hold_is_the_search():
    """Live, 2026-11-11: 「列出桌面檔名裡有報價的檔案」 listed all 75 things on the Desktop."""
    from app.agent.skills import file_browse

    assert file_browse._extract_query("列出桌面檔名裡有報價的檔案") == "報價"
    assert file_browse._extract_query("桌面有沒有檔名有逐字稿的檔案") == "逐字稿"
    assert file_browse._extract_query("下載資料夾裡名字含「合約」的有哪些") == "合約"
    assert file_browse._extract_query("列出桌面有哪些東西") is None
