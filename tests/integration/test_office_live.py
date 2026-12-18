"""office_live_* on a real Excel and Word: a workbook and a document of the test's own are
opened the way the owner opens files (Windows' own open), then read, changed in place
with a backup made first, read back, and closed without saving. Runs only when Office
is installed and NOTHING of the owner's is open in it."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app.desktop import office_live
from app.tools import manifest
from app.tools.registry import dispatch, ensure_loaded


def _owner_has_office_open() -> bool:
    try:
        return bool(office_live.open_documents())
    except Exception:  # noqa: BLE001
        return True


def _wait_open(name: str, seconds: float = 40.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if any(d["name"] == name for d in office_live.open_documents()):
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1.0)
    return False


def _close(name: str, app: str) -> None:
    def _do():
        prog = "Excel.Application" if app == "excel" else "Word.Application"
        a = office_live._app(prog)
        if a is None:
            return
        items = office_live._books(a) if app == "excel" else office_live._docs(a)
        for item in items:
            if str(item.Name) == name:
                item.Close(False) if app == "excel" else item.Close(0)
        left = office_live._books(a) if app == "excel" else office_live._docs(a)
        if not left:
            a.Quit()
    office_live._run(_do)


@pytest.mark.skipif(os.name != "nt", reason="Windows Office")
def _open_in_office(path: Path, exe: str) -> None:
    """Open the file the way the owner would, in the program Windows lists for it.

    A file type can lose its chosen program (2026-11-05 on this machine: .docx had no
    user choice left and os.startfile put Windows' 「選擇開啟方式」 picker in front of
    the owner). App Paths names the program that answers Word.Application /
    Excel.Application - Microsoft Office or WPS - so that one is started directly."""
    import subprocess
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe) as k:
            program = winreg.QueryValue(k, None)
    except OSError:
        program = ""
    if program and Path(program.strip('"')).exists():
        subprocess.Popen([program.strip('"'), str(path)])
    else:
        os.startfile(str(path))


def test_open_workbook_and_document_are_changed_in_place(tmp_path):
    from app.agent import safety

    if _owner_has_office_open():
        pytest.skip("something is open in Office: not touched")
    ensure_loaded()
    import openpyxl
    from docx import Document

    book = tmp_path / "小言測試帳.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "帳"
    ws.append(["項目", "金額"])
    ws.append(["電費", 1200])
    ws.append(["水費", 300])
    wb.save(book)
    note = tmp_path / "小言測試信.docx"
    d = Document()
    d.add_paragraph("王先生您好：")
    d.add_paragraph("會議改在星期三下午兩點。")
    d.save(note)

    _open_in_office(book, "excel.exe")
    assert _wait_open(book.name), "Excel did not open the test workbook"
    try:
        listed = dispatch("office_live_list", {})
        assert listed.success and book.name in listed.summary
        read = dispatch("office_live_read", {"document": book.name})
        assert read.success and read.data["rows"][1] == ["電費", 1200]
        # the owner's own workbook: asked first
        v = safety.evaluate("office_live_edit", {"document": book.name, "cells": {"B4": "=SUM(B2:B3)"}})
        assert v["requires_confirmation"], v
        edited = dispatch("office_live_edit", {"document": book.name, "cells": {"A4": "合計", "B4": "=SUM(B2:B3)"},
                                               "append_rows": [["瓦斯費", "450"]]})
        assert edited.success and edited.verified, (edited.summary, edited.error_message)
        assert any(w.get("cell") == "B4" and w["now"] == 1500 for w in edited.data["written"])
        assert any(w.get("row") == 5 and w["now"] == ["瓦斯費", 450] for w in edited.data["written"])
        backup = Path(edited.data["backup"])
        assert backup.exists()
        assert openpyxl.load_workbook(backup).active["B3"].value == 300          # the state before
        assert openpyxl.load_workbook(book).active["B4"].value is None          # not saved: disk unchanged
        bad = dispatch("office_live_edit", {"document": "不存在.xlsx", "cells": {"A1": 1}})
        assert not bad.success and bad.error_type in ("not_open", "which_document")
    finally:
        _close(book.name, "excel")

    _open_in_office(note, "Winword.exe")
    assert _wait_open(note.name), "Word did not open the test document"
    try:
        r = dispatch("office_live_read", {"document": note.name})
        assert r.success and "星期三" in r.data["text"]
        edited = dispatch("office_live_edit", {"document": note.name,
                                               "replace": [{"find": "星期三", "with": "星期四"}],
                                               "append": "敬祝 順心", "save": True})
        assert edited.success and edited.verified, (edited.summary, edited.error_message)
        assert edited.data["changes"][0]["times"] == 1 and edited.data["saved"]
        assert "星期四" in office_live.word_read(note.name)["text"]
        refused = dispatch("office_live_edit", {"document": note.name, "replace": [{"find": "沒有這句", "with": "x"}]})
        assert not refused.success and refused.error_type == "not_in_document"
        assert Path(edited.data["backup"]).exists()
    finally:
        _close(note.name, "word")
    saved = Document(note)
    assert any("星期四" in p.text for p in saved.paragraphs) and any("敬祝" in p.text for p in saved.paragraphs)

    manifest.record([{"tool_name": n, "test_name": "test_open_workbook_and_document_are_changed_in_place",
                      "passed": True} for n in ("office_live_list", "office_live_read", "office_live_edit")])


def test_a_word_form_is_filled_however_its_words_are_spaced(tmp_path):
    """The owner's listing form (2026-11-20): words laid out 「管 理 費」 in table cells,
    「0 坪」 with spaces, a description longer than Word's 255-character replace, a line
    break written as the two characters \n, a change already made, text across two cells."""
    if _owner_has_office_open():
        pytest.skip("something is open in Office: not touched")
    ensure_loaded()
    from docx import Document

    form = tmp_path / "小言測試物件表.docx"
    d = Document()
    d.add_paragraph("案名：仁和國中別墅")
    d.add_paragraph("建物  0 坪")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "管 理 費", "無"
    t.cell(1, 0).text, t.cell(1, 1).text = "社區名稱", ""
    d.add_paragraph("物件特色描述")
    d.save(form)

    _open_in_office(form, "Winword.exe")
    assert _wait_open(form.name), "Word did not open the test form"
    long_text = "物件特色描述\\n" + "\n".join(f"{i}. 稀有邊間、採光通風極佳，近商圈與快速道路，生活機能完整。" for i in range(1, 9))
    assert len(long_text) > 255
    try:
        r = dispatch("office_live_read", {"document": form.name})
        assert r.success and "管 理 費\t無" in r.data["text"], r.data["text"]
        across = dispatch("office_live_edit", {"document": form.name,
                                               "replace": [{"find": "管 理 費\t無", "with": "x"}]})
        assert not across.success and "跨了表格" in across.error_message
        edited = dispatch("office_live_edit", {"document": form.name, "replace": [
            {"find": "仁和國中別墅", "with": "宜誠禾雅"},
            {"find": "0 坪", "with": "8.16坪"},
            {"find": "管理費", "with": "管理費（月）"},
            {"find": "社區名稱", "with": "社區名稱\\n宜誠禾雅"},
            {"find": "物件特色描述", "with": long_text}], "save": True})
        assert edited.success and edited.verified, (edited.summary, edited.error_message)
        again = dispatch("office_live_edit", {"document": form.name,
                                              "replace": [{"find": "仁和國中別墅", "with": "宜誠禾雅"}]})
        assert again.success and "已經是新的內容" in again.summary, again.summary
        text = office_live.word_read(form.name)["text"]
    finally:
        _close(form.name, "word")
    assert "宜誠禾雅" in text and "仁和國中別墅" not in text
    assert "8.16坪" in text and "管理費（月）" in text.replace(" ", "")
    assert "\\n" not in text and "8. 稀有邊間" in text
    saved = Document(form)
    paras = [p.text for p in saved.paragraphs]
    assert any(p.startswith("8. 稀有邊間") for p in paras) and "物件特色描述" in paras
