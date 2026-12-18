"""Undo what 小言 changed, and edit a document in place - through the real executor, in
real temporary workspaces. Live, 「剛剛整理的照片幫我復原」 had no tool to use and 「把標題
改成…」 wrote a second document; these are the tools that were missing.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app.agent import executor
from app.db import database
from app.files import undo_journal
from app.tools import manifest


@pytest.fixture(autouse=True)
def _own_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo")


def _run(name, args, confirmed=False, roots=None):
    return executor.run_tool(name, args, confirmed=confirmed, allowed_roots=roots)


def _ws(tmp_path: Path, level: str) -> str:
    d = tmp_path / level
    d.mkdir(parents=True, exist_ok=True)
    database.init_db()
    database.add_workspace(f"test-{level}", str(d), level)
    return str(d)


def test_sorting_photos_by_month_can_be_undone(tmp_path):
    from PIL import Image

    folder = Path(_ws(tmp_path, "organize"))
    roots = [str(folder)]
    for name, (year, month) in (("a.jpg", (2025, 3)), ("b.jpg", (2026, 8))):
        Image.new("RGB", (8, 8)).save(folder / name)
        moment = time.mktime((year, month, 15, 12, 0, 0, 0, 0, -1))
        os.utime(folder / name, (moment, moment))

    done = _run("file_organize_by_date", {"folder": str(folder)}, confirmed=True, roots=roots)
    assert done.success and done.verified, (done.error_type, done.data)
    assert "moves" in done.private_keys, "the move list is for the journal, not the model"
    assert (folder / "2025-03" / "a.jpg").exists()

    undo = _run("file_undo_last", {}, roots=roots)
    assert undo.success and undo.verified, (undo.error_type, undo.summary, undo.data)
    assert sorted(p.name for p in folder.iterdir()) == ["a.jpg", "b.jpg"], "back, month folders gone"

    again = _run("file_undo_last", {}, roots=roots)
    assert not again.success and again.error_type == "nothing_to_undo"
    manifest.record([{"tool_name": "file_undo_last",
                      "test_name": "test_sorting_photos_by_month_can_be_undone", "passed": True}])


def test_a_document_xiaoyan_made_is_edited_in_place_and_the_edit_can_be_undone(tmp_path):
    from docx import Document

    out = Path(_ws(tmp_path, "output"))
    roots = [str(out)]
    target = out / "會議記錄.docx"
    made = _run("create_document", {"title": "會議記錄", "body": "預算\n人力\n時程",
                                    "path": str(target)}, roots=roots)
    assert made.success and target.exists(), (made.error_type, made.data)

    edit = _run("document_edit", {"path": str(target), "title": "九月例會",
                                  "replace": [{"old": "人力", "new": "人員"}]}, roots=roots)
    assert not edit.needs_confirmation, "its own fresh draft is edited without a question"
    assert edit.success and edit.verified, (edit.error_type, edit.summary)
    texts = [p.text for p in Document(str(target)).paragraphs]
    assert texts[0] == "九月例會" and "人員" in "\n".join(texts) and "人力" not in "\n".join(texts)
    assert sorted(p.name for p in out.iterdir()) == ["會議記錄.docx"], "no second copy"

    undo = _run("file_undo_last", {}, roots=roots)
    assert undo.success, (undo.error_type, undo.summary)
    texts = [p.text for p in Document(str(target)).paragraphs]
    assert texts[0] == "會議記錄" and "人力" in "\n".join(texts)
    manifest.record([{"tool_name": "document_edit",
                      "test_name": "test_a_document_xiaoyan_made_is_edited_in_place_and_the_edit_can_be_undone",
                      "passed": True}])


def test_editing_the_users_own_document_asks_first(tmp_path):
    from docx import Document

    out = Path(_ws(tmp_path, "output"))
    roots = [str(out)]
    mine = out / "我的報告.docx"
    doc = Document()
    doc.add_paragraph("第一段")
    doc.save(str(mine))
    before = mine.read_bytes()

    pending = _run("document_edit", {"path": str(mine), "append": ["補充"]}, roots=roots)
    assert not pending.success and pending.needs_confirmation
    assert mine.read_bytes() == before, "unconfirmed, nothing changes"

    done = _run("document_edit", {"path": str(mine), "append": ["補充"]}, confirmed=True, roots=roots)
    assert done.success and done.verified
    assert [p.text for p in Document(str(mine)).paragraphs] == ["第一段", "補充"]


def test_a_named_subfolder_of_downloads_is_what_gets_listed(tmp_path, monkeypatch):
    from app.agent.skills import file_browse

    home = tmp_path / "home"
    photos = home / "Downloads" / "xiaoyan-photos-t1"
    photos.mkdir(parents=True)
    (home / "Downloads" / "other.txt").write_text("x", encoding="utf-8")
    (photos / "a.jpg").write_bytes(b"1" * 10)
    (photos / "b.jpg").write_bytes(b"2" * 3000)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    conv = "round6-subfolder"
    env = file_browse.run(f"列出下載資料夾裡 {photos.name} 資料夾的檔案", conv)
    assert env and "a.jpg" in env["friendly_message"] and "other.txt" not in env["friendly_message"]

    from app.agent import router

    info = router._resolve_browse_selection(conv, "第二個是什麼檔案？多大？")
    assert info["meta"]["reason"] == "file_info"
    assert "b.jpg" in info["friendly_message"] and "KB" in info["friendly_message"]
