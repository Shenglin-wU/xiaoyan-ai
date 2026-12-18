"""Round 7 (live): 「記下了」 with nothing kept, 「打開它的所在資料夾」 searching for a file
called 它的所在, 「有沒有重複的檔案」 read as a search, and the 照片 folder left after undo.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import direct_local_tasks, user_memory
from app.agent.skills import file_browse
from app.files import undo_journal
from app.tools import results


def _rules(text):
    return [f for f in user_memory.extract(text)["facts"] if f["key"].startswith("rule:")]


def test_a_standing_instruction_is_remembered():
    rules = _rules("以後幫我存檔的時候，檔名前面都加上日期，像 2026-09-12 這樣")
    assert len(rules) == 1 and "日期" in rules[0]["value"]
    assert _rules("從現在開始，Excel 一律存到文件資料夾")
    assert not _rules("為什麼每次都這樣？"), "a question is not an instruction"
    assert not _rules("以後每天早上提醒我喝水"), "a schedule belongs to routines"
    assert not _rules("做完之後幫我存到桌面")
    facts = user_memory.extract("以後回答我盡量用條列式")["facts"]
    assert [f["key"] for f in facts] == ["reply_style"], "the reply style is not also a rule"


def test_a_rule_is_recalled_for_a_request_that_does_not_repeat_its_words():
    memories = [{"kind": "preference", "key": "rule:以後檔名加日期", "value": "以後檔名前面加日期"}]
    memories += [{"kind": "fact", "key": f"k{i}", "value": f"雜事{i}"} for i in range(12)]
    chosen = user_memory.select_relevant("幫我做一份購物清單", memories, limit=3)
    assert memories[0] in chosen


@pytest.fixture
def _opened(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return results.ok("已開啟", {}, verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    return calls


def test_it_and_its_folder_point_back_to_the_file_just_mentioned(tmp_path, monkeypatch, _opened):
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF")
    from app.db import database

    monkeypatch.setattr(database, "recent_messages", lambda cid, limit=8, **_: [
        {"role": "user", "content": "我剛剛下載的那個 PDF 在哪裡？"},
        {"role": "assistant", "content": f"在下載資料夾：`{pdf}`"}])
    env = direct_local_tasks._open_any_local_item("幫我打開它的所在資料夾", "c1")
    assert _opened == [("desktop_open_path", {"path": str(tmp_path)})]
    assert env["meta"]["reason"] == "direct_open_referenced_item" and "report.pdf" in env["friendly_message"]

    _opened.clear()
    direct_local_tasks._open_any_local_item("打開那個檔案", "c1")
    assert _opened == [("desktop_open_path", {"path": str(pdf)})]


def test_with_nothing_to_point_back_to_the_loop_decides(monkeypatch, _opened):
    from app.db import database

    monkeypatch.setattr(database, "recent_messages", lambda cid, limit=8, **_: [])
    assert direct_local_tasks._open_any_local_item("幫我打開它的所在資料夾", "c2") is None
    assert _opened == [], "no disk-wide search for a pronoun"


def test_asking_about_duplicates_is_not_a_listing():
    assert not file_browse._eligible("下載資料夾裡 photos 資料夾有沒有重複的檔案？")


def test_undo_removes_the_folder_made_for_the_move(tmp_path, monkeypatch):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo")
    folder = tmp_path / "dups"
    new = folder / "照片"
    new.mkdir(parents=True)
    undo_journal.note_tool_result("file_create_directory", results.ok("", {"path": str(new)}), group="t")
    for name in ("a.jpg", "b.jpg"):
        (new / name).write_bytes(b"x")
        undo_journal.note_tool_result("file_move", results.ok("", {
            "src": str(folder / name), "dst": str(new / name)}), group="t")
    r = undo_journal.undo_last()
    assert r["restored"] == 2
    assert sorted(p.name for p in folder.iterdir()) == ["a.jpg", "b.jpg"], "照片 is gone again"
