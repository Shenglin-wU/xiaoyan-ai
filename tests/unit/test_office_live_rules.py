"""office_live_edit is held to the edit rule of document_edit (2026-10-22, item 6): the
open document's file decides - 小言's own draft is changed, the owner's is asked about
first, and one never saved (no file to check) is the owner's."""

from __future__ import annotations

from app.agent import safety
from app.desktop import office_live
from app.files import undo_journal


def _verdict(monkeypatch, path: str, ours: bool):
    monkeypatch.setattr(office_live, "full_path", lambda document, app="": path)
    monkeypatch.setattr(undo_journal, "produced_by_xiaoyan", lambda p: ours)
    return safety.evaluate("office_live_edit", {"document": "帳.xlsx", "cells": {"B4": 1}},
                           allowed_roots=[str(__import__("app").paths.DATA_ROOT)])


def test_the_owner_s_open_document_is_asked_about_first(monkeypatch, tmp_path):
    from app import paths

    own = str(paths.DATA_ROOT / "output" / "帳.xlsx")
    assert _verdict(monkeypatch, own, ours=False)["requires_confirmation"]
    assert not _verdict(monkeypatch, own, ours=True)["requires_confirmation"]
    assert _verdict(monkeypatch, "", ours=True)["requires_confirmation"]       # never saved


def test_reading_and_listing_never_ask():
    for name in ("office_live_list", "office_live_read"):
        assert not safety.evaluate(name, {"document": "帳.xlsx"})["requires_confirmation"]


def test_which_program_by_the_file_s_kind(monkeypatch):
    assert office_live.which_app("報價.xlsx") == "excel"
    assert office_live.which_app("信.docx") == "word"
    monkeypatch.setattr(office_live, "open_documents",
                        lambda: [{"app": "word", "name": "會議紀錄.docx", "path": "", "saved": True}])
    assert office_live.which_app("會議紀錄") == "word"
    assert office_live.which_app("") == "word"


def test_a_file_open_in_office_is_not_written_on_disk(monkeypatch, tmp_path):
    from app.tools import file_changes

    book = tmp_path / "帳.xlsx"
    monkeypatch.setattr(office_live, "open_as", lambda path: "excel")
    r = file_changes._open_in_office(book)
    assert r.error_type == "file_open_in_office" and r.data["recommended_tool"] == "office_live_edit"
    monkeypatch.setattr(office_live, "open_as", lambda path: "")
    assert file_changes._open_in_office(book) is None


def test_a_noun_ending_in_the_ones_above_is_a_whole_sentence():
    from app.agent import vague_request as v

    assert v.unfinished("在我開著的 Excel 帳本最下面加一列「合計」，金額用公式加總上面的") == ""
    assert v.unfinished("幫我把桌面的") and v.unfinished("把剛剛的")


def test_the_question_names_the_file_and_the_change(monkeypatch):
    monkeypatch.setattr(office_live, "full_path", lambda document, app="": "")
    v = safety.evaluate("office_live_edit", {"document": "家用帳.xlsx",
                                             "cells": {"A5": "合計", "B5": "=SUM(B2:B4)"}})
    assert v["summary"] == "改開著的「家用帳.xlsx」：A5 寫「合計」、B5 寫公式 =SUM(B2:B4)（改之前先備份，不存檔；接下來這份文件的修改就不再逐一問你）"
