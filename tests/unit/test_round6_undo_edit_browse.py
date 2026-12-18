"""Round 6 (live): no undo, no in-place document edit, a named subfolder ignored,
and 「第二個是什麼檔案？多大？」 opening the item instead of describing it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import safety
from app.agent.skills import file_browse
from app.files import browse, undo_journal
from app.tools import results


@pytest.fixture(autouse=True)
def _own_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo")


def test_a_named_folder_inside_a_known_place_is_the_one_listed(tmp_path):
    (tmp_path / "xiaoyan-photos-e467").mkdir()
    (tmp_path / "檔案").mkdir()
    named = "列出下載資料夾裡 xiaoyan-photos-e467 資料夾的檔案"
    assert browse._named_child(tmp_path, named) == str(tmp_path / "xiaoyan-photos-e467")
    # 「檔案」 is an everyday word: it only means the folder when called one.
    assert browse._named_child(tmp_path, "列出桌面的檔案") == str(tmp_path)
    assert browse._named_child(tmp_path, "列出桌面的 檔案資料夾") == str(tmp_path / "檔案")


def test_asking_about_an_item_is_not_opening_it():
    assert file_browse.asks_about("第二個是什麼檔案？多大？")
    assert file_browse.asks_about("第3個多大")
    assert not file_browse.asks_about("打開第二個")
    assert not file_browse.asks_about("第二個")
    assert not file_browse.asks_about("第二個的內容是什麼")


def test_describing_an_item_reports_type_and_size_without_reading(tmp_path):
    photo = tmp_path / "b.jpg"
    photo.write_bytes(b"x" * 2048)
    env = file_browse.describe_selection({"path": str(photo), "name": "b.jpg"}, 2)
    text = env["friendly_message"]
    assert "b.jpg" in text and "JPG 圖片" in text and "KB" in text and "第 2 個" in text
    assert env["meta"]["reason"] == "file_info"


def test_editing_the_users_own_document_asks_but_one_xiaoyan_made_does_not(tmp_path):
    doc = tmp_path / "報告.docx"
    doc.write_bytes(b"")
    assert safety.evaluate("document_edit", {"path": str(doc)})["requires_confirmation"]
    undo_journal.record("create", created=[doc])
    verdict = safety.evaluate("document_edit", {"path": str(doc)})
    assert not verdict["requires_confirmation"] and verdict["risk"] == "low"
    assert not safety.evaluate("file_undo_last", {})["requires_confirmation"]


def test_a_move_is_journaled_and_undone_without_overwriting(tmp_path):
    src, dst = tmp_path / "a.txt", tmp_path / "sub" / "a.txt"
    dst.parent.mkdir()
    dst.write_text("moved", encoding="utf-8")
    undo_journal.note_tool_result("file_move", results.ok("", {"src": str(src), "dst": str(dst)}))
    assert undo_journal.last_undoable()["kind"] == "move"

    r = undo_journal.undo_last()
    assert r["ok"] and r["restored"] == 1 and src.read_text(encoding="utf-8") == "moved"
    assert not dst.parent.exists(), "the folder it emptied is removed"
    assert not undo_journal.undo_last()["ok"], "an undone change is not undone twice"

    # Something already back in the original place is never overwritten.
    other = tmp_path / "b.txt"
    other.write_text("user's", encoding="utf-8")
    moved = tmp_path / "b-moved.txt"
    moved.write_text("mine", encoding="utf-8")
    undo_journal.record("move", moves=[(other, moved)])
    r = undo_journal.undo_last()
    assert r["restored"] == 0 and r["skipped"] and other.read_text(encoding="utf-8") == "user's"


def test_a_document_does_not_open_with_its_title_twice(tmp_path, monkeypatch):
    from docx import Document

    from app.files import workspace_policy
    from app.tools import office

    monkeypatch.setattr(workspace_policy, "can_write", lambda _p: True)
    target = tmp_path / "會議記錄.docx"
    r = office._create_document({"title": "會議記錄", "path": str(target), "blocks": [
        {"type": "heading", "text": "會議記錄"}, {"type": "paragraph", "text": "預算"}]})
    assert r.success, r.error_message
    assert [p.text for p in Document(str(target)).paragraphs] == ["會議記錄", "預算"]


def test_one_requests_moves_are_undone_together_but_not_an_earlier_request(tmp_path):
    folder = tmp_path / "photos"
    (folder / "照片").mkdir(parents=True)
    earlier = tmp_path / "earlier.txt"
    (tmp_path / "moved-earlier.txt").write_text("e", encoding="utf-8")
    undo_journal.record("move", moves=[(earlier, tmp_path / "moved-earlier.txt")], group="task-1")
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (folder / "照片" / name).write_bytes(b"x")
        undo_journal.note_tool_result("file_move", results.ok("", {
            "src": str(folder / name), "dst": str(folder / "照片" / name)}), group="task-2")

    r = undo_journal.undo_last()
    assert r["restored"] == 3 and "3 個檔案" in r["summary"]
    assert sorted(p.name for p in folder.iterdir()) == ["a.jpg", "b.jpg", "c.jpg"]
    assert not earlier.exists(), "the earlier request is a separate undo"
    assert undo_journal.undo_last()["restored"] == 1 and earlier.exists()


def test_a_failed_or_unexecuted_call_is_not_journaled():
    undo_journal.note_tool_result("file_move", results.fail("denied", ""))
    assert undo_journal.last_undoable() is None
