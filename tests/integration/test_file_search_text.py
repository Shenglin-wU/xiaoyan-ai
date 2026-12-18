"""file_search_text through the real executor, in a temporary workspace: it reads
the CONTENT of text / Word / Excel files and names the ones that mention the words.

「下載資料夾裡哪些檔案有提到報價？」 had nothing that looks inside a file: the answer
was a list of names. Also: slides and PDFs are saved where the user asked.
"""

from __future__ import annotations

from docx import Document
from openpyxl import Workbook

from app.agent import executor
from app.db import database
from app.tools import manifest


def test_files_that_mention_the_words_are_found_by_their_content(tmp_path):
    folder = tmp_path / "search"
    (folder / "sub").mkdir(parents=True)
    database.init_db()
    database.add_workspace("test-search-text", str(folder), "output")
    roots = [str(folder)]
    (folder / "a.txt").write_text("報價單：冷氣安裝，總價 35000 元", encoding="utf-8")
    (folder / "b.txt").write_text("九月會議記錄", encoding="utf-8")
    doc = Document()
    doc.add_paragraph("附件是上次的報價，請參考")
    doc.save(folder / "sub" / "c.docx")
    wb = Workbook()
    wb.active.append(["品項", "報價"])
    wb.save(folder / "d.xlsx")
    (folder / "photo.jpg").write_bytes(b"\xff\xd8\xff" + "報價".encode("utf-8"))

    r = executor.run_tool("file_search_text", {"root": str(folder), "text": "報價"}, allowed_roots=roots)
    assert r.success and r.verified and not r.needs_confirmation, (r.error_type, r.summary)
    found = sorted(m["name"] for m in r.data["matches"])
    assert found == ["a.txt", "c.docx", "d.xlsx"], found
    assert "35000" in next(m["snippet"] for m in r.data["matches"] if m["name"] == "a.txt")

    none = executor.run_tool("file_search_text", {"root": str(folder), "text": "不存在的字"}, allowed_roots=roots)
    assert none.success and none.data["matches"] == [] and "沒有一個提到" in none.summary

    manifest.record([{"tool_name": "file_search_text",
                      "test_name": "test_files_that_mention_the_words_are_found_by_their_content",
                      "passed": True}])


def test_slides_and_pdf_go_where_the_user_asked(tmp_path):
    out = tmp_path / "docs"
    out.mkdir()
    database.init_db()
    database.add_workspace("test-office-path", str(out), "output")
    roots = [str(out)]

    ppt = executor.run_tool("create_presentation", {
        "title": "台灣夜市", "path": str(out / "夜市.pptx"),
        "slides": [{"title": "文化", "bullets": ["a"]}, {"title": "名店", "bullets": ["b"]},
                   {"title": "美食", "bullets": ["c"]}]}, allowed_roots=roots)
    assert ppt.success and (out / "夜市.pptx").exists(), (ppt.error_type, ppt.summary)
    assert str(out) in ppt.summary and "內容頁 3 張" in ppt.summary

    pdf = executor.run_tool("create_pdf", {"title": "月報", "body": "第一段",
                                           "path": str(out / "月報.pdf")}, allowed_roots=roots)
    assert pdf.success and (out / "月報.pdf").exists(), (pdf.error_type, pdf.summary)

    manifest.record([
        {"tool_name": "create_presentation", "test_name": "test_slides_and_pdf_go_where_the_user_asked", "passed": True},
        {"tool_name": "create_pdf", "test_name": "test_slides_and_pdf_go_where_the_user_asked", "passed": True},
    ])
