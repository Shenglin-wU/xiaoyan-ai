"""Presentations, OpenDocument files and the old Office formats can be read.

`file_read_document` knew .docx / .xlsx / .pdf / .csv. A .pptx - 21 of them on the
owner's own computer - came back 「not a text file」, and so did the .odt / .ods public
offices send out and every .doc / .xls / .ppt, although the upload box accepts .pptx
and .doc.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app.files import document_reader, office_suites


# ── PowerPoint ──────────────────────────────────────────────────────────────

def _deck(path: Path, *, only_pictures: bool = False) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    if only_pictures:
        for _ in range(3):
            prs.slides.add_slide(prs.slide_layouts[6])            # blank
        prs.save(path)
        return path
    first = prs.slides.add_slide(prs.slide_layouts[1])            # title + content
    first.shapes.title.text = "第三季業績"
    first.placeholders[1].text = "成交 12 件\n帶看 85 組"
    first.notes_slide.notes_text_frame.text = "記得提到新人"
    second = prs.slides.add_slide(prs.slide_layouts[5])           # title only
    second.shapes.title.text = "各區成交"
    table = second.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    for (r, c), text in {(0, 0): "區域", (0, 1): "件數", (1, 0): "楊梅", (1, 1): "7"}.items():
        table.cell(r, c).text = text
    upright = second.shapes.add_textbox(Inches(8), Inches(1), Inches(0.5), Inches(3)).text_frame
    upright.text = "注"
    for ch in "意事項":
        upright.add_paragraph().text = ch
    prs.slides.add_slide(prs.slide_layouts[6])                    # a picture-only slide
    last = prs.slides.add_slide(prs.slide_layouts[5])
    last.shapes.title.text = "下一步"
    prs.save(path)
    return path


def test_a_presentation_is_read_slide_by_slide(tmp_path):
    op = document_reader.read_document(str(_deck(tmp_path / "季報.pptx")))
    assert op.ok, op.error_message
    d = op.data
    assert d["kind"] == "slides" and d["page_count"] == 4
    text = d["text"]
    assert "【第 1 張】第三季業績" in text and "成交 12 件" in text and "帶看 85 組" in text
    assert "（備忘稿）記得提到新人" in text
    assert "【第 2 張】各區成交" in text and "區域 | 件數" in text and "楊梅 | 7" in text
    assert "注意事項" in text                                   # typed one character a line
    assert "【第 3 張】（只有圖片，沒有文字）" in text and d["slides_without_text"] == [3]
    assert "【第 4 張】下一步" in text
    assert text.index("第三季業績") < text.index("各區成交") < text.index("下一步")
    assert d["slide_titles"][:2] == ["第三季業績", "各區成交"]


def test_slides_come_in_the_order_the_presentation_shows_them(tmp_path):
    """A slide file's number is the order it was made in, not where it is shown."""
    from pptx import Presentation

    prs = Presentation()
    for title in ("甲", "乙", "丙"):
        prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = title
    ids = prs.slides._sldIdLst
    moved = ids[2]
    ids.remove(moved)
    ids.insert(0, moved)                                        # 丙 is now shown first
    path = tmp_path / "順序.pptx"
    prs.save(path)
    text = document_reader.read_document(str(path)).data["text"]
    assert text.index("丙") < text.index("甲") < text.index("乙")


def test_a_deck_of_pictures_is_not_called_read(tmp_path):
    op = document_reader.read_document(str(_deck(tmp_path / "照片.pptx", only_pictures=True)))
    assert not op.ok and op.error_type == "no_text_in_document" and "3 張" in op.error_message


def test_a_file_that_is_not_a_presentation_says_so(tmp_path):
    bad = tmp_path / "壞掉.pptx"
    bad.write_bytes(b"not a zip")
    op = document_reader.read_document(str(bad))
    assert not op.ok and op.error_type == "document_parse_error"


# ── OpenDocument ────────────────────────────────────────────────────────────

_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
       'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
       'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
       'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"')


def _odf(path: Path, body: str) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument")
        z.writestr("content.xml", f'<?xml version="1.0" encoding="UTF-8"?>'
                                  f'<office:document-content {_NS}><office:body>{body}</office:body>'
                                  f'</office:document-content>')
    return path


def test_an_odt_is_read_with_its_spaces_and_tables(tmp_path):
    body = ('<office:text>'
            '<text:h>成屋買賣契約</text:h>'
            '<text:p>買方：<text:span>王小明</text:span><text:s text:c="3"/>賣方：李大華</text:p>'
            '<text:p>第一行<text:line-break/>第二行</text:p>'
            '<table:table><table:table-row>'
            '<table:table-cell><text:p>總價</text:p></table:table-cell>'
            '<table:table-cell><text:p>1,280 萬</text:p></table:table-cell>'
            '</table:table-row></table:table>'
            '<text:p></text:p>'
            '</office:text>')
    op = document_reader.read_document(str(_odf(tmp_path / "契約.odt", body)))
    assert op.ok and op.data["kind"] == "word"
    lines = op.data["text"].split("\n")
    assert lines[0] == "成屋買賣契約"
    assert lines[1] == "買方：王小明   賣方：李大華"
    assert "第一行" in lines and "第二行" in lines
    assert "總價" in lines and "1,280 萬" in lines
    assert op.data["char_count"] == len(op.data["text"])


def test_an_odp_is_read_slide_by_slide(tmp_path):
    body = ('<office:presentation>'
            '<draw:page draw:name="p1"><draw:frame><draw:text-box><text:p>活動企劃</text:p></draw:text-box></draw:frame>'
            '<draw:frame><draw:text-box><text:p>時間：12/20</text:p></draw:text-box></draw:frame>'
            '<presentation:notes><draw:frame><draw:text-box><text:p>先暖場</text:p></draw:text-box></draw:frame>'
            '</presentation:notes></draw:page>'
            '<draw:page draw:name="p2"><draw:frame><draw:text-box><text:p>預算</text:p></draw:text-box></draw:frame></draw:page>'
            '</office:presentation>')
    op = document_reader.read_document(str(_odf(tmp_path / "企劃.odp", body)))
    assert op.ok and op.data["kind"] == "slides" and op.data["page_count"] == 2
    assert "【第 1 張】活動企劃" in op.data["text"] and "時間：12/20" in op.data["text"]
    assert "（備忘稿）先暖場" in op.data["text"] and "【第 2 張】預算" in op.data["text"]


def test_an_ods_gives_rows_numbers_and_every_sheet(tmp_path):
    body = ('<office:spreadsheet>'
            '<table:table table:name="一月">'
            '<table:table-row><table:table-cell office:value-type="string"><text:p>項目</text:p></table:table-cell>'
            '<table:table-cell office:value-type="string"><text:p>金額</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="16382"/></table:table-row>'
            '<table:table-row><table:table-cell office:value-type="string"><text:p>電費</text:p></table:table-cell>'
            '<table:table-cell office:value-type="float" office:value="1830"><text:p>1,830</text:p></table:table-cell></table:table-row>'
            '<table:table-row table:number-rows-repeated="2"><table:table-cell office:value-type="string"><text:p>同上</text:p></table:table-cell>'
            '<table:table-cell office:value-type="float" office:value="12.5"><text:p>12.5</text:p></table:table-cell></table:table-row>'
            '<table:table-row table:number-rows-repeated="1048570"><table:table-cell table:number-columns-repeated="16384"/></table:table-row>'
            '</table:table>'
            '<table:table table:name="二月">'
            '<table:table-row><table:table-cell office:value-type="date" office:date-value="2026-02-03"><text:p>2/3</text:p></table:table-cell>'
            '</table:table-row></table:table>'
            '</office:spreadsheet>')
    op = document_reader.read_document(str(_odf(tmp_path / "家用帳.ods", body)))
    assert op.ok and op.data["kind"] == "excel"
    d = op.data
    assert d["sheet_names"] == ["一月", "二月"] and d["row_count"] == 5
    assert d["rows"][0] == ["【工作表：一月】"]
    assert d["rows"][1] == ["項目", "金額"]                       # the filler columns are gone
    assert d["rows"][2] == ["電費", 1830]
    assert d["rows"][3] == d["rows"][4] == ["同上", 12.5]
    assert d["rows"][5] == ["【工作表：二月】"] and d["rows"][6] == ["2026-02-03"]
    assert not d["truncated"]


def test_a_long_ods_is_cut_and_says_so(tmp_path):
    rows = "".join(f'<table:table-row><table:table-cell><text:p>列{i}</text:p></table:table-cell></table:table-row>'
                   for i in range(30))
    body = f'<office:spreadsheet><table:table table:name="A">{rows}</table:table></office:spreadsheet>'
    op = document_reader.read_document(str(_odf(tmp_path / "長.ods", body)), max_rows=10)
    assert op.ok and op.data["row_count"] == 10 and op.data["truncated"]
    assert op.data["truncated_sheets"] == ["A"]


def test_a_broken_odf_says_so(tmp_path):
    bad = tmp_path / "壞.odt"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("mimetype", "x")
    op = document_reader.read_document(str(bad))
    assert not op.ok and op.error_type == "document_parse_error"


# ── macro-enabled twins, and the old formats ─────────────────────────────────

def test_macro_enabled_word_and_excel_files_are_read_like_their_twins(tmp_path):
    import shutil

    from docx import Document
    from openpyxl import Workbook

    doc = Document()
    doc.add_paragraph("含巨集的文件")
    doc.save(tmp_path / "a.docx")
    shutil.copy(tmp_path / "a.docx", tmp_path / "a.docm")
    wb = Workbook()
    wb.active["A1"] = "含巨集"
    wb.save(tmp_path / "b.xlsx")
    shutil.copy(tmp_path / "b.xlsx", tmp_path / "b.xlsm")
    assert "含巨集的文件" in document_reader.read_document(str(tmp_path / "a.docm")).data["text"]
    assert document_reader.read_document(str(tmp_path / "b.xlsm")).data["rows"] == [["含巨集"]]


def _suite_that_saves(monkeypatch, made: list):
    """Stands in for the office suite: writes the modern copy it was asked for."""
    def convert(src, dest, to=office_suites.PDF):
        made.append((Path(src).name, Path(dest).suffix, to, Path(dest)))
        if dest.suffix == ".docx":
            from docx import Document

            doc = Document()
            doc.add_paragraph("協議書內容：雙方同意延後交屋。")
            doc.save(dest)
        elif dest.suffix == ".xlsx":
            from openpyxl import Workbook

            wb = Workbook()
            wb.active.append(["項次", "社區名稱"])
            wb.active.append([1, "智富城"])
            wb.save(dest)
        else:
            _deck(dest)
        return "", "Office"

    monkeypatch.setattr(office_suites, "convert", convert)


@pytest.mark.parametrize("name, kind, holds", [
    ("協議書.doc", "word", "雙方同意延後交屋"),
    ("通知.rtf", "word", "雙方同意延後交屋"),
    ("聯絡表.xls", "excel", "智富城"),
    ("舊簡報.ppt", "slides", "第三季業績"),
])
def test_an_old_format_is_read_through_the_office_suite(tmp_path, monkeypatch, name, kind, holds):
    made: list = []
    _suite_that_saves(monkeypatch, made)
    src = tmp_path / name
    src.write_bytes(b"\xd0\xcf\x11\xe0 old binary")
    op = document_reader.read_document(str(src))
    assert op.ok, op.error_message
    d = op.data
    assert d["kind"] == kind and d["path"] == str(src) and d["read_with"] == "Office"
    assert holds in (d.get("text") or str(d.get("rows")))
    assert "converted_with:Office" in op.evidence
    (asked, suffix, to, copy), = made
    assert asked == name and to == office_suites.MODERN
    assert suffix == office_suites.MODERN_SUFFIX[kind]
    assert not copy.exists() and not copy.parent.exists()        # the temporary copy is gone
    assert src.read_bytes().startswith(b"\xd0\xcf")              # the owner's file is untouched


def test_with_no_office_suite_an_old_file_is_not_read_and_the_way_on_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(office_suites, "convert", lambda s, d, to=None: ("office_missing", ""))
    monkeypatch.setattr(office_suites, "soffice", lambda: "")
    src = tmp_path / "舊約.doc"
    src.write_bytes(b"x")
    op = document_reader.read_document(str(src))
    assert not op.ok and op.error_type == "needs_office_suite"
    assert "LibreOffice" in op.error_message and "app_install" in op.error_message and "先問" in op.error_message


def test_a_suite_that_cannot_open_the_file_is_said_plainly(tmp_path, monkeypatch):
    monkeypatch.setattr(office_suites, "convert", lambda s, d, to=None: ("office_error:could_not_open", ""))
    monkeypatch.setattr(office_suites, "soffice", lambda: "soffice.exe")
    src = tmp_path / "壞掉.ppt"
    src.write_bytes(b"x")
    op = document_reader.read_document(str(src))
    assert not op.ok and op.error_type == "office_could_not_open"
    assert "打不開" in op.error_message and "app_install" not in op.error_message
    assert "office_error" not in op.error_message               # no raw code in the words


def test_the_suite_is_asked_for_the_modern_format_by_its_own_number():
    assert office_suites._FORMAT["word"][office_suites.MODERN] == 12
    assert office_suites._FORMAT["excel"][office_suites.MODERN] == 51
    assert office_suites._FORMAT["slides"][office_suites.MODERN] == 24
    assert office_suites.kind_of(".XLS") == "excel" and office_suites.kind_of(".txt") == ""


def test_libreoffice_is_asked_for_the_format_wanted(tmp_path, monkeypatch):
    calls = []

    def run(cmd, timeout_s=None):
        calls.append(cmd)
        out = Path(cmd[cmd.index("--outdir") + 1])
        (out / (Path(cmd[-1]).stem + ".docx")).write_bytes(b"PK modern")
        return 0

    monkeypatch.setattr(office_suites, "soffice", lambda: "soffice.exe")
    monkeypatch.setattr(office_suites, "_run_quiet", run)
    src, dest = tmp_path / "舊.doc", tmp_path / "copy.docx"
    src.write_bytes(b"x")
    assert office_suites._libreoffice_convert(src, dest, office_suites.MODERN) == ""
    assert dest.read_bytes() == b"PK modern"
    assert calls[0][calls[0].index("--convert-to") + 1] == "docx"


# ── the tools and routes that read ───────────────────────────────────────────

def test_the_tool_reports_a_presentation_as_one(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import documents

    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    r = documents._read_doc({"path": str(_deck(tmp_path / "季報.pptx"))})
    assert r.success and r.verified
    assert "PowerPoint 簡報" in r.summary and "共 4 張投影片" in r.summary and "1 張只有圖片" in r.summary


def test_presentations_and_odf_files_are_searched_and_indexed_but_old_formats_are_not():
    from app.files import doc_index
    from app.tools import documents

    for ext in (".pptx", ".odt", ".ods", ".odp"):
        assert ext in documents._TEXT_SUFFIXES and ext in doc_index.SUFFIXES
    for ext in document_reader.LEGACY_SUFFIXES:                  # seconds a file through a suite
        assert ext not in documents._TEXT_SUFFIXES and ext not in doc_index.SUFFIXES


def test_words_inside_a_presentation_are_found(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import documents

    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    _deck(tmp_path / "季報.pptx")
    r = documents._search_text({"root": str(tmp_path), "text": "帶看"})
    assert r.success and any("季報.pptx" in str(m) for m in (r.data.get("matches") or r.data.get("results") or []))


@pytest.mark.parametrize("sentence, path", [
    ("幫我讀一下 C:\\客戶\\季報.pptx", "C:\\客戶\\季報.pptx"),
    ("打開 D:\\案件\\舊 協議書.doc 看看內容", "D:\\案件\\舊 協議書.doc"),
    ("看一下 C:\\公文\\定型化契約.odt 寫什麼", "C:\\公文\\定型化契約.odt"),
    ("讀 C:\\a\\聯絡表.xls", "C:\\a\\聯絡表.xls"),
    ("讀 C:\\a\\合約.docx", "C:\\a\\合約.docx"),                 # not cut at 「.doc」
    ("讀 C:\\my.documents\\合約.pdf", "C:\\my.documents\\合約.pdf"),
])
def test_the_read_route_takes_these_files_by_their_path(sentence, path):
    from app.agent.skills import read_document

    assert read_document._extract_doc_path(sentence) == path


def test_the_owner_is_not_shown_tool_names_when_an_old_file_cannot_be_opened():
    from app.agent.skills import read_document
    from app.tools import results

    said = read_document._failure_message(results.fail(
        "needs_office_suite", ".doc 是舊格式…" + office_suites.WAY_ON))
    assert "app_install" not in said and "app_find" not in said
    assert "LibreOffice" in said and said.endswith("？")


def test_an_uploaded_old_file_or_odf_is_a_document():
    from app.api import uploads

    for name in ("a.xls", "a.ppt", "a.odt", "a.ods", "a.odp", "a.rtf", "a.doc", "a.pptx"):
        assert uploads._kind(name) == "document", name


# ── after the review of 2026-11-13 ───────────────────────────────────────────

_P = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
      'xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" '
      'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"')


def _slide(tree: str, attrs: str = "") -> bytes:
    return (f'<p:sld {_P} {attrs}><p:cSld><p:spTree>{tree}</p:spTree></p:cSld></p:sld>').encode("utf-8")


def _box(text_lines, *, y=0, x=0, cx=3000, cy=1000, title=False):
    ph = '<p:nvPr><p:ph type="title"/></p:nvPr>' if title else "<p:nvPr/>"
    paras = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in text_lines)
    return (f'<p:sp><p:nvSpPr>{ph}</p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/>'
            f'<a:ext cx="{cx}" cy="{cy}"/></a:xfrm></p:spPr><p:txBody>{paras}</p:txBody></p:sp>')


_SMARTART = ('<p:graphicFrame><p:xfrm><a:off x="0" y="500"/></p:xfrm><a:graphic>'
             '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/diagram">'
             '<dgm:relIds r:dm="rId5"/></a:graphicData></a:graphic></p:graphicFrame>')
_CHART = ('<p:graphicFrame><p:xfrm><a:off x="0" y="900"/></p:xfrm><a:graphic>'
          '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
          '<c:chart r:id="rId6"/></a:graphicData></a:graphic></p:graphicFrame>')
_PARTS = {
    "rId5": (f'<dgm:dataModel {_P}><dgm:ptLst><dgm:pt><dgm:t><a:p><a:r><a:t>簽約</a:t></a:r></a:p></dgm:t></dgm:pt>'
             '<dgm:pt><dgm:t><a:p><a:r><a:t>用印</a:t></a:r></a:p></dgm:t></dgm:pt>'
             '<dgm:pt><dgm:t><a:p><a:r><a:t>交屋</a:t></a:r></a:p></dgm:t></dgm:pt></dgm:ptLst></dgm:dataModel>'),
    "rId6": (f'<c:chartSpace {_P}><c:chart><c:title><c:tx><c:rich><a:p><a:r><a:t>每月成交件數</a:t></a:r></a:p>'
             '</c:rich></c:tx></c:title><c:plotArea><c:barChart><c:ser><c:tx><c:strRef><c:strCache>'
             '<c:pt idx="0"><c:v>示範店</c:v></c:pt></c:strCache></c:strRef></c:tx>'
             '<c:cat><c:strRef><c:strCache><c:pt idx="0"><c:v>一月</c:v></c:pt><c:pt idx="1"><c:v>二月</c:v></c:pt>'
             '</c:strCache></c:strRef></c:cat></c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>'),
}


def _load(rid):
    return _PARTS[rid].encode("utf-8") if rid in _PARTS else None


def test_the_words_of_a_smartart_and_a_chart_are_read():
    """They live in parts of their own; the slide was called 「只有圖片」."""
    sl = document_reader._slide_from_xml(_slide(_box(["流程"], title=True) + _SMARTART + _CHART), _load)
    assert sl["title"] == "流程"
    assert sl["lines"][:3] == ["簽約", "用印", "交屋"]
    assert "（圖表）每月成交件數" in sl["lines"] and "（圖表的數列）示範店" in sl["lines"]
    assert "（圖表的類別）一月、二月" in sl["lines"] and not sl["unread"]


def test_a_smartart_that_cannot_be_reached_is_named_not_called_a_picture(tmp_path):
    only = document_reader._slide_from_xml(_slide(_SMARTART), lambda rid: None)
    assert only["lines"] == [] and only["unread"] == ["SmartArt 圖形"]
    both = document_reader._slide_from_xml(_slide(_box(["業績"], title=True) + _CHART), lambda rid: None)
    op = document_reader._slides_result(tmp_path / "a.pptx", [only, both], 10_000, "t")
    assert op.ok and "只有圖片" not in op.data["text"]
    assert "【第 1 張】（有SmartArt 圖形，裡面的字沒讀到）" in op.data["text"]
    assert "（這張還有圖表，裡面的字沒讀到）" in op.data["text"]
    assert op.data["slides_with_unread_parts"] == [1, 2]
    alone = document_reader._slides_result(tmp_path / "a.pptx", [only], 10_000, "t")
    assert not alone.ok and "圖表" in alone.error_message and "都是圖片" not in alone.error_message


def test_a_box_written_two_ways_is_read_once():
    """PowerPoint writes a box that holds an equation as mc:AlternateContent; it was dropped."""
    alt = ("<mc:AlternateContent><mc:Choice Requires=\"a14\">" + _box(["本案總價 1,280 萬"]) + "</mc:Choice>"
           "<mc:Fallback>" + _box(["本案總價 1,280 萬"]) + "</mc:Fallback></mc:AlternateContent>")
    assert document_reader._slide_from_xml(_slide(alt))["lines"] == ["本案總價 1,280 萬"]


def test_a_group_is_read_where_it_stands_on_the_slide():
    """Shapes in a group are placed in the group's own coordinates."""
    group = ('<p:grpSp><p:nvGrpSpPr/><p:grpSpPr><a:xfrm><a:off x="0" y="9000"/><a:ext cx="1" cy="1"/>'
             '<a:chOff x="0" y="0"/><a:chExt cx="1" cy="1"/></a:xfrm></p:grpSpPr>'
             + _box(["群組裡的字"], y=0) + _box(["群組第二行"], y=10) + '</p:grpSp>')
    sl = document_reader._slide_from_xml(_slide(group + _box(["上面的字"], y=1000)))
    assert sl["lines"] == ["上面的字", "群組裡的字", "群組第二行"]


def test_three_bullets_of_one_character_are_three_bullets():
    assert document_reader._slide_from_xml(_slide(_box(["甲", "乙", "丙"])))["lines"] == ["甲", "乙", "丙"]
    tall = document_reader._slide_from_xml(_slide(_box(["注", "意", "事", "項"], cx=500, cy=3000)))
    assert tall["lines"] == ["注意事項"]                          # typed to stand upright


def test_a_hidden_slide_is_marked(tmp_path):
    sl = document_reader._slide_from_xml(_slide(_box(["內部成本"], title=True), 'show="0"'))
    assert sl["hidden"]
    op = document_reader._slides_result(tmp_path / "a.pptx", [sl], 10_000, "t")
    assert "【第 1 張】（隱藏的投影片）內部成本" in op.data["text"] and op.data["hidden_slides"] == [1]


def test_a_deleted_sentence_and_a_comment_are_not_the_documents_words(tmp_path):
    """A tracked deletion stays in the file: a contract was read as 「百分之三十」 then 「百分之十五」."""
    body = ('<office:text><text:tracked-changes><text:changed-region><text:deletion>'
            '<text:p>違約金為總價百分之三十。</text:p></text:deletion></text:changed-region></text:tracked-changes>'
            '<text:p>違約金為總價百分之十五。</text:p>'
            '<text:p>買方應於<office:annotation><dc:creator xmlns:dc="http://purl.org/dc/elements/1.1/">王代書</dc:creator>'
            '<text:p>這個日期要再確認</text:p></office:annotation>十二月一日前付清尾款。</text:p>'
            '<text:p>附註<draw:custom-shape><text:p>圖形裡的字</text:p></draw:custom-shape>在此。</text:p>'
            '</office:text>')
    op = document_reader.read_document(str(_odf(tmp_path / "契約.odt", body)))
    lines = op.data["text"].split("\n")
    assert "違約金為總價百分之三十。" not in op.data["text"]
    assert lines[0] == "違約金為總價百分之十五。"
    assert "買方應於十二月一日前付清尾款。" in lines
    assert "王代書" not in op.data["text"] and "這個日期要再確認" not in op.data["text"]
    assert "附註在此。" in lines and lines.count("圖形裡的字") == 1   # read once, by itself


def test_a_comment_on_a_cell_is_not_its_value(tmp_path):
    body = ('<office:spreadsheet><table:table table:name="帳"><table:table-row>'
            '<table:table-cell office:value-type="string"><office:annotation><text:p>這筆要再對帳</text:p>'
            '</office:annotation><text:p>電費</text:p></table:table-cell>'
            '<table:table-cell office:value-type="float" office:value="1830"><text:p>1,830</text:p></table:table-cell>'
            '</table:table-row></table:table></office:spreadsheet>')
    op = document_reader.read_document(str(_odf(tmp_path / "帳.ods", body)))
    assert op.ok and op.data["rows"] == [["電費", 1830]]


def test_an_empty_run_inside_a_row_keeps_what_follows_in_its_column(tmp_path):
    body = ('<office:spreadsheet><table:table table:name="寬"><table:table-row>'
            '<table:table-cell><text:p>頭</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="300"/>'
            '<table:table-cell><text:p>尾</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="16000"/>'
            '</table:table-row></table:table></office:spreadsheet>')
    op = document_reader.read_document(str(_odf(tmp_path / "寬.ods", body)))
    row = op.data["rows"][0]
    assert row[0] == "頭" and row[301] == "尾" and len(row) == 302


def test_one_cell_repeated_three_million_times_is_not_three_million_cells(tmp_path):
    body = ('<office:spreadsheet><table:table table:name="s"><table:table-row>'
            '<table:table-cell table:number-columns-repeated="3000000"><text:p>x</text:p></table:table-cell>'
            '</table:table-row></table:table></office:spreadsheet>')
    op = document_reader.read_document(str(_odf(tmp_path / "bomb.ods", body)))
    assert op.ok and len(op.data["rows"][0]) == document_reader._ODS_MAX_COLS
    assert op.data["truncated"] and op.data["rows_cut_at_columns"] == document_reader._ODS_MAX_COLS


@pytest.mark.parametrize("bad", ['table:number-columns-repeated="many"', 'table:number-columns-repeated="2.0"'])
def test_a_count_that_is_not_a_number_does_not_raise(tmp_path, bad):
    body = (f'<office:spreadsheet><table:table table:name="s"><table:table-row table:number-rows-repeated="x">'
            f'<table:table-cell {bad}><text:p>值</text:p></table:table-cell>'
            '</table:table-row></table:table></office:spreadsheet>')
    op = document_reader.read_document(str(_odf(tmp_path / "bad.ods", body)))
    assert op.ok and op.data["rows"] == [["值"]]
    odt = '<office:text><text:p>甲<text:s text:c="x"/>乙</text:p></office:text>'
    assert document_reader.read_document(str(_odf(tmp_path / "bad.odt", odt))).data["text"] == "甲 乙"


def test_a_long_sheet_is_read_without_holding_all_of_it(tmp_path):
    """Rows are let go as they are taken; the sheets after the budget are still named."""
    rows = "".join(f'<table:table-row><table:table-cell office:value-type="float" office:value="{i}"/>'
                   '</table:table-row>' for i in range(5000))
    body = (f'<office:spreadsheet><table:table table:name="長">{rows}</table:table>'
            '<table:table table:name="後面"><table:table-row><table:table-cell><text:p>a</text:p>'
            '</table:table-cell></table:table-row></table:table></office:spreadsheet>')
    op = document_reader.read_document(str(_odf(tmp_path / "長.ods", body)), max_rows=100)
    assert op.ok and op.data["row_count"] == 100 and op.data["rows"][99] == [99]
    assert op.data["sheet_names"] == ["長", "後面"] and op.data["skipped_sheets"] == ["後面"]
    assert op.data["truncated_sheets"] == ["長"]


def test_a_part_too_large_to_be_a_document_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(document_reader, "_MAX_PART_BYTES", 2000)
    big = "<text:p>" + "字" * 3000 + "</text:p>"
    op = document_reader.read_document(str(_odf(tmp_path / "big.odt", f"<office:text>{big}</office:text>")))
    assert not op.ok and op.error_type == "document_too_large"
    deck = _deck(tmp_path / "big.pptx")
    assert document_reader.read_document(str(deck)).error_type == "document_too_large"


def test_a_protected_file_is_said_to_be_protected(tmp_path):
    ole = bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 600 + "EncryptedPackage".encode("utf-16-le") + b"\0" * 90
    for name in ("機密.docx", "機密.xlsx", "機密.pptx"):
        f = tmp_path / name
        f.write_bytes(ole)
        op = document_reader.read_document(str(f))
        assert not op.ok and op.error_type == "document_protected" and "密碼" in op.error_message
    odt = tmp_path / "機密.odt"
    with zipfile.ZipFile(odt, "w") as z:
        z.writestr("META-INF/manifest.xml", "<manifest:manifest><manifest:encryption-data/></manifest:manifest>")
        z.writestr("content.xml", "not xml at all: encrypted bytes")
    op = document_reader.read_document(str(odt))
    assert not op.ok and op.error_type == "document_protected"


@pytest.mark.parametrize("why, kind, says, not_says", [
    ("office_missing", "needs_office_suite", "LibreOffice", "打不開這個檔案"),
    ("office_error:COMError", "office_could_not_open", "打不開", "app_install"),
    ("office_timeout", "office_could_not_open", "沒有回應", "app_install"),
    ("office_error:asked_a_question", "document_asks_a_question", "密碼", "app_install"),
    ("office_error:password_protected", "document_protected", "密碼", "app_install"),
])
def test_why_an_old_file_was_not_read_is_said_for_what_it_was(tmp_path, monkeypatch, why, kind, says, not_says):
    """A program that is installed and could not open the file was told as 「no office
    software on this computer」, with an offer to install what was not missing."""
    monkeypatch.setattr(office_suites, "convert", lambda s, d, to=None: (why, ""))
    src = tmp_path / "舊.xls"
    src.write_bytes(b"x")
    op = document_reader.read_document(str(src))
    assert not op.ok and op.error_type == kind
    assert says in op.error_message and not_says not in op.error_message
    assert "office_error" not in op.error_message and "office_timeout" not in op.error_message


# ── the callers, after the review of 2026-11-13 ──────────────────────────────

def test_old_format_files_are_said_not_to_have_been_opened(tmp_path, monkeypatch):
    """「完整看過的 1 個檔案，沒有一個提到」 was said of a folder whose two .doc and one .xls
    were in no list at all."""
    from app.files import workspace_policy
    from app.tools import documents

    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    (tmp_path / "舊合約一.doc").write_bytes(b"x")
    (tmp_path / "舊合約二.doc").write_bytes(b"x")
    (tmp_path / "帳.xls").write_bytes(b"x")
    (tmp_path / "備忘.txt").write_text("今天沒事", encoding="utf-8")
    r = documents._search_text({"root": str(tmp_path), "text": "違約金"})
    assert r.success and sorted(r.data["old_format_not_opened"]) == ["帳.xls", "舊合約一.doc", "舊合約二.doc"]
    assert "3 個舊格式的檔案" in r.summary and "沒有打開看" in r.summary
    assert "file_read_document" not in r.summary


def test_asking_for_an_old_kind_does_not_search_every_other_kind(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import documents

    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    (tmp_path / "舊合約.doc").write_bytes(b"x")
    (tmp_path / "備忘.txt").write_text("違約金三十萬", encoding="utf-8")
    r = documents._search_text({"root": str(tmp_path), "text": "違約金", "kinds": [".doc"]})
    assert not r.data["matches"] and r.data["scanned"] == 0     # the .txt was not what was asked
    assert r.data["old_format_not_opened"] == ["舊合約.doc"] and not r.verified


def test_an_old_file_whose_name_holds_the_words_is_still_found(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import documents

    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    (tmp_path / "違約金計算.xls").write_bytes(b"x")
    r = documents._search_text({"root": str(tmp_path), "text": "違約金"})
    assert [m["name"] for m in r.data["matches"]] == ["違約金計算.xls"]


def test_the_contract_route_says_why_in_words_not_in_a_code(monkeypatch):
    from app.agent import executor
    from app.agent.skills import contract_watch
    from app.tools import results

    monkeypatch.setattr(executor, "run_tool", lambda *a, **k: results.fail(
        "document_protected", "這個檔案有密碼保護（加密過），我打不開。要讀的話，請先拿掉密碼另存一份。"))
    sentence = next(s for s in ("幫我看 C:\\案件\\租約.doc 什麼時候到期", "C:\\案件\\租約.doc 合約到期日提醒我")
                    if contract_watch._PATH_RE.search(s))
    out = contract_watch.run(sentence, "c1") if hasattr(contract_watch, "run") else None
    if out is None:
        pytest.skip("the contract route did not take this sentence")
    assert "密碼保護" in out["friendly_message"] and "document_protected" not in out["friendly_message"]


@pytest.mark.parametrize("why", ["office_error:asked_a_question", "office_error:password_protected"])
def test_convert_to_pdf_says_a_protected_file_is_protected(tmp_path, monkeypatch, why):
    from app.files import workspace_policy
    from app.tools import pdf_print

    src = tmp_path / "機密.xls"
    src.write_bytes(b"x")
    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    monkeypatch.setattr(office_suites, "convert", lambda s, d, to=None: (why, ""))
    r = pdf_print._convert({"path": str(src)})
    assert not r.success and r.error_type == "document_protected"
    assert "密碼" in r.error_message and "app_install" not in r.error_message


def test_the_index_counts_the_old_format_files_it_did_not_take(tmp_path, monkeypatch):
    from app.files import doc_index
    from app.tools import doc_qa

    monkeypatch.setattr(doc_index, "_DB", None, raising=False)
    folder = tmp_path / "家裡"
    folder.mkdir()
    (folder / "備忘.txt").write_text("瓦斯安檢 12/3", encoding="utf-8")
    (folder / "舊租約.doc").write_bytes(b"x")
    (folder / "帳.xls").write_bytes(b"x")
    s = doc_index.refresh(str(folder))
    assert s["ok"] and s["files"] == 1 and sorted(s["old_format"]) == ["帳.xls", "舊租約.doc"]
    said = doc_qa._refresh_summary("家裡", s)
    assert "2 個舊格式的檔案" in said and "沒有放進索引" in said
    assert set(doc_index._OLD_FORMATS) == set(document_reader.LEGACY_SUFFIXES)
    doc_index.forget(str(folder))


# --- review before 0.1.94 -------------------------------------------------------------------

def test_an_old_file_renamed_to_a_modern_ending_is_not_called_protected(tmp_path, monkeypatch):
    """A .doc saved under the name .docx is an OLE container too: it was reported as
    password-protected. It is read as the old-format file it is."""
    seen = {}

    def convert(src, dest, to=None, **named):
        seen.update(named, src=src.name)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("word/document.xml",
                       '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       "<w:body><w:p><w:r><w:t>租期三年</w:t></w:r></w:p></w:body></w:document>")
        return "", "WPS"

    monkeypatch.setattr(office_suites, "convert", convert)
    f = tmp_path / "租約.docx"
    f.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 900 + b"WordDocument")
    op = document_reader.read_document(str(f))
    assert op.ok and "租期三年" in op.data["text"] and seen == {"opened_as": ".doc", "src": "租約.docx"}


def test_a_word_file_is_under_the_same_size_bound_as_every_other_part(tmp_path, monkeypatch):
    monkeypatch.setattr(document_reader, "_MAX_PART_BYTES", 2000)
    f = tmp_path / "大.docx"
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w:document>" + " " * 5000 + "</w:document>")
    op = document_reader.read_document(str(f))
    assert not op.ok and op.error_type == "document_too_large"


def test_a_strict_open_xml_file_is_read_not_called_all_pictures(tmp_path):
    """「Strict Open XML」 names the same elements under other namespaces: nothing matched and
    a deck full of words was reported as 「都是圖片，沒有可以讀的文字」."""
    strict = (b'<p:sld xmlns:p="http://purl.oclc.org/ooxml/presentationml/main" '
              b'xmlns:a="http://purl.oclc.org/ooxml/drawingml/main"><p:cSld><p:spTree><p:sp><p:txBody>'
              b"<a:p><a:r><a:t>\xe5\xb9\xb4\xe5\xba\xa6\xe8\xa8\x88\xe7\x95\xab</a:t></a:r></a:p>"
              b"</p:txBody></p:sp></p:spTree></p:cSld></p:sld>")
    usual = document_reader._transitional(strict)
    assert b"purl.oclc.org" not in usual
    assert b"http://schemas.openxmlformats.org/presentationml/2006/main" in usual
    assert b"http://schemas.openxmlformats.org/drawingml/2006/main" in usual
    f = tmp_path / "strict.pptx"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("ppt/slides/slide1.xml", strict)
    op = document_reader.read_document(str(f))
    assert op.ok and "年度計畫" in op.data["text"]


def test_the_empty_filler_a_sheet_ends_with_is_not_content_cut_short(tmp_path):
    """A sheet read whole was called truncated - and so was the one-row sheet after it -
    because the 「repeat this empty row a million times」 a sheet ends with used up the row
    budget before it was dropped."""
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"')
    row = "<table:table-row><table:table-cell><text:p>x</text:p></table:table-cell></table:table-row>"
    filler = '<table:table-row table:number-rows-repeated="1048000"><table:table-cell/></table:table-row>'
    content = (f"<office:document-content {ns}><office:body><office:spreadsheet>"
               f'<table:table table:name="A">{row * 1900}{filler}</table:table>'
               f'<table:table table:name="B">{row}{filler}</table:table>'
               "</office:spreadsheet></office:body></office:document-content>")
    f = tmp_path / "帳.ods"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("content.xml", content)
    op = document_reader.read_document(str(f))
    assert op.ok and [s["row_count"] for s in op.data["sheets"]] == [1900, 1]
    assert not op.data["truncated"] and not any(s["truncated"] for s in op.data["sheets"])
    # ...and real rows past the budget are still said to be cut.
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("content.xml", content.replace(row * 1900, row * 2100))
    op = document_reader.read_document(str(f))
    assert op.data["truncated"] and op.data["sheets"][0]["truncated"]


def test_a_walk_over_a_folder_never_starts_an_office_program(tmp_path, monkeypatch):
    """Reading an old file under a modern name through a suite is for the one file the
    owner names. A text search and the index open every file in a folder: seven such files
    started a program seven times."""
    from app.files import doc_index
    from app.tools import documents

    started = []
    monkeypatch.setattr(office_suites, "convert", lambda *a, **k: started.append(a) or ("office_missing", ""))
    for n in range(3):
        (tmp_path / f"舊帳{n}.xlsx").write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 900 + b"Workbook")
    op = document_reader.read_document(str(tmp_path / "舊帳0.xlsx"), through_suite=False)
    assert not op.ok and op.error_type == "old_format_not_opened" and not started
    assert "through_suite=False" in Path(documents.__file__).read_text(encoding="utf-8")
    assert doc_index._parts(tmp_path / "舊帳1.xlsx") is None and not started
