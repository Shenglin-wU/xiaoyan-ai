"""Real create_spreadsheet integration test.

Drives create_spreadsheet through the registry/executor, asserts a real .xlsx is
written with correct content (honest verified evidence), that the single-sheet
shorthand works, and that empty input fails honestly (never fakes success).
Records the manifest on pass so the tool is exposed to the LLM.
"""

from __future__ import annotations

import os

import pytest

from app.agent import executor
from app.tools import manifest, office

pytestmark = pytest.mark.skipif(not office._xlsx_available(),
                                reason="openpyxl required")


def _run(name, args=None):
    return executor.run_tool(name, args or {})


def test_create_spreadsheet_writes_real_xlsx_and_manifest():
    r = _run("create_spreadsheet", {
        "title": "測試報表",
        "sheets": [{"name": "銷售", "headers": ["月份", "金額"],
                    "rows": [["一月", 100], ["二月", 200]]}]})
    assert r.success and r.executed and r.verified
    path = r.data["local_path"]
    assert os.path.exists(path) and os.path.getsize(path) > 0
    assert r.data["row_count"] == 2 and r.data["sheet_count"] == 1

    # 真的能打開、內容正確
    import openpyxl
    wb = openpyxl.load_workbook(path)
    assert "銷售" in wb.sheetnames
    ws = wb["銷售"]
    assert [c.value for c in ws[1]] == ["月份", "金額"]
    assert ws["A2"].value == "一月" and ws["B3"].value == 200

    # 單表簡化寫法(headers/rows)
    r2 = _run("create_spreadsheet", {"title": "清單", "headers": ["項目"],
                                     "rows": [["A"], ["B"]]})
    assert r2.success and os.path.exists(r2.data["local_path"])

    # 空內容 → 誠實失敗,不假裝成功
    empty = _run("create_spreadsheet", {"title": "空"})
    assert not empty.success

    manifest.record([{"tool_name": "create_spreadsheet",
                      "test_name": "test_create_spreadsheet_writes_real_xlsx_and_manifest",
                      "passed": True}])


@pytest.mark.skipif(not office._docx_available(), reason="python-docx required")
def test_create_document_writes_real_docx_and_manifest():
    r = _run("create_document", {
        "title": "季度報告",
        "blocks": [{"type": "heading", "text": "摘要", "level": 1},
                   {"type": "paragraph", "text": "本季營收成長。"},
                   {"type": "bullet", "text": "重點一"},
                   {"type": "bullet", "text": "重點二"}]})
    assert r.success and r.executed and r.verified
    path = r.data["local_path"]
    assert os.path.exists(path) and os.path.getsize(path) > 0

    from docx import Document
    doc = Document(path)
    texts = [p.text for p in doc.paragraphs]
    assert "季度報告" in texts and "摘要" in texts and "本季營收成長。" in texts
    assert "重點一" in texts

    # 純文字 body 簡化寫法
    r2 = _run("create_document", {"title": "便箋", "body": "第一段\n第二段"})
    assert r2.success and os.path.exists(r2.data["local_path"])
    # 空內容誠實失敗
    assert not _run("create_document", {}).success

    manifest.record([{"tool_name": "create_document",
                      "test_name": "test_create_document_writes_real_docx_and_manifest",
                      "passed": True}])



@pytest.mark.skipif(not office._pdf_available(), reason="PDF generator required")
def test_create_pdf_writes_real_pdf_and_manifest():
    title = "\u5c0f\u8a00\u6b63\u5f0f\u7248 PDF \u6e2c\u8a66"
    paragraph = "\u5c0f\u8a00 AI \u9700\u8981\u80fd\u767b\u5165\u3001\u8a9e\u97f3\u8fa8\u8b58\u3001\u7522\u751f PDF \u8207\u4e0b\u8f09\u6280\u80fd\u3002"
    r = _run("create_pdf", {
        "title": title,
        "blocks": [{"type": "heading", "text": "\u9a57\u6536\u6458\u8981", "level": 1},
                   {"type": "paragraph", "text": paragraph},
                   {"type": "bullet", "text": "\u5feb\u901f PDF \u8def\u5f91\u8981\u4fdd\u7559\u7e41\u4e2d\u5167\u5bb9\u3002"}]})
    assert r.success and r.executed and r.verified
    path = r.data["local_path"]
    assert path.endswith(".pdf")
    assert r.data["mime_type"] == "application/pdf"
    assert r.data["artifact_type"] == "pdf"
    assert r.data["engine"] in {"reportlab", "playwright"}
    assert os.path.exists(path) and os.path.getsize(path) > 1000
    with open(path, "rb") as f:
        assert f.read(5) == b"%PDF-"
    from pypdf import PdfReader
    extracted = "\n".join((page.extract_text() or "") for page in PdfReader(path).pages)
    assert "\u5c0f\u8a00" in extracted
    assert "\u9a57\u6536\u6458\u8981" in extracted

    r2 = _run("create_pdf", {"title": "\u4fbf\u7b8bPDF", "body": "\u7b2c\u4e00\u6bb5\n\u7b2c\u4e8c\u6bb5"})
    assert r2.success and r2.data["local_path"].endswith(".pdf")
    assert not _run("create_pdf", {}).success

    manifest.record([{"tool_name": "create_pdf",
                      "test_name": "test_create_pdf_writes_real_pdf_and_manifest",
                      "passed": True}])


@pytest.mark.skipif(not office._pptx_available(), reason="python-pptx required")
def test_create_presentation_writes_real_pptx_and_manifest():
    r = _run("create_presentation", {
        "title": "產品簡報", "subtitle": "2026",
        "slides": [{"title": "背景", "bullets": ["市場成長", "使用者需求"]},
                   {"title": "方案", "bullets": ["小言 AI"]}]})
    assert r.success and r.executed and r.verified
    path = r.data["local_path"]
    assert os.path.exists(path) and os.path.getsize(path) > 0
    assert r.data["slide_count"] == 3   # 標題頁 + 2 內容頁

    from pptx import Presentation
    prs = Presentation(path)
    assert len(prs.slides) == 3
    titles = []
    for s in prs.slides:
        if s.shapes.title:
            titles.append(s.shapes.title.text)
    assert "產品簡報" in titles and "背景" in titles and "方案" in titles

    assert not _run("create_presentation", {}).success

    manifest.record([{"tool_name": "create_presentation",
                      "test_name": "test_create_presentation_writes_real_pptx_and_manifest",
                      "passed": True}])


def test_a_designed_deck_has_layouts_charts_motion_and_cjk_fonts(tmp_path):
    """「作成精美ppt，結果只有打文字 沒有插圖、動畫」."""
    import zipfile

    from pptx import Presentation

    from app.tools import slide_design

    path = tmp_path / "deck.pptx"
    built = slide_design.build("楊梅中正路大樓行情", "實價登錄整理", [
        {"title": "重點", "bullets": ["鼎藏學苑均價最高", "喆園總價親民", "屋齡 5 年內為主"]},
        {"title": "關鍵數字", "bullets": ["鼎藏學苑：30.7 萬/坪", "喆園：26.9 萬/坪"]},
        {"title": "均價比較", "layout": "chart",
         "chart": {"type": "column", "categories": ["鼎藏學苑", "喆園"],
                   "series": [{"name": "萬/坪", "values": [30.7, 26.9]}]}},
        {"title": "市場觀察", "bullets": ["新成屋行情持續走高，指標建案已到 37 萬/坪",
                                      "屋齡五年左右的中古大樓，總價仍在一千萬以內",
                                      "兩房產品最受小家庭青睞", "車位價格另計", "資料來源：內政部實價登錄"]},
    ], path, design={"colors": {"background": "#FFFFFF", "primary": "#1F5A3D", "accent": "#C9A227"},
                     "fonts": {"title": "黑體", "body": "黑體"},
                     "decorations": [{"shape": "ellipse", "x": 70, "y": -10, "w": 36, "h": 60,
                                      "color": "accent", "opacity": 30, "on": "cover"}]})
    assert built["layouts"] == ["cards", "stats", "chart", "bullets"]
    prs = Presentation(str(path))
    assert len(prs.slides) == 5 and prs.slide_width > prs.slide_height
    assert any(sh.has_chart for sh in prs.slides[3].shapes)
    # The cover carries the deck's own decoration (no fixed artwork any more: 2026-11-15).
    assert any(sh.shape_type == 1 and not sh.text_frame.text for sh in prs.slides[0].shapes), "cover decoration"
    assert built["design"]["given"]
    xml = zipfile.ZipFile(path).read("ppt/slides/slide2.xml").decode("utf-8")
    assert "<p:transition" in xml and "<p:timing" in xml and 'filter="fade"' in xml
    assert 'typeface="Microsoft JhengHei"' in xml


def test_a_word_file_names_a_chinese_font(tmp_path):
    """Opened in WPS, every Chinese character of a report was an empty box."""
    import zipfile

    from docx import Document

    from app.tools import office

    doc = Document()
    office._use_cjk_fonts(doc)
    doc.add_paragraph("楊梅區均價約 26.9 萬")
    path = tmp_path / "r.docx"
    doc.save(str(path))
    styles = zipfile.ZipFile(path).read("word/styles.xml").decode("utf-8")
    assert 'w:eastAsia="Microsoft JhengHei"' in styles
    assert "eastAsiaTheme" not in styles.split('w:styleId="Normal"')[1].split("</w:style>")[0]


def test_a_spreadsheet_can_carry_a_chart_and_says_so():
    """「把這三個月的營收做成圖表」 had no tool that could draw one."""
    r = _run("create_spreadsheet", {
        "title": "營收", "headers": ["月份", "營收（萬）"],
        "rows": [["七月", 120], ["八月", 150], ["九月", 98]],
        "chart": {"type": "bar", "title": "第三季營收"}})
    assert r.success and r.verified and r.data["chart"] is True
    assert "chart_written" in r.verification_evidence and "圖表" in r.summary
    import zipfile
    with zipfile.ZipFile(r.data["local_path"]) as z:
        assert any(n.startswith("xl/charts/chart") for n in z.namelist())

    no_data = _run("create_spreadsheet", {"title": "空", "headers": ["月份", "營收"],
                                          "chart": {"type": "line"}})
    assert no_data.success and no_data.data["chart"] is False and "沒有畫成" in no_data.summary

    words = _run("create_spreadsheet", {"title": "文字", "headers": ["月份", "營收"],
                                        "rows": [["七月", "120 萬"], ["八月", "150萬"]],
                                        "chart": {"type": "bar"}})
    assert words.success and words.data["chart"] is False and "純數字" in words.summary

    manifest.record([{"tool_name": "create_spreadsheet",
                      "test_name": "test_a_spreadsheet_can_carry_a_chart_and_says_so",
                      "passed": True}])

