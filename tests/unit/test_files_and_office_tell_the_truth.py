"""Reading and making files: what the result says is what the file holds.

Reproduced by a reviewer on 0.1.46, each a verified=True that was not true:
- a CSV saved by Excel on zh-TW Windows (cp950) was read as 「���」;
- only the active Excel sheet was read, the rest skipped with truncated=False;
- file_search_text said 「沒有一個提到」 about files it had skipped or half read;
- run_python printed Chinese as garbage, crashed on 简体/emoji, let a grandchild
  outlive the timeout, and cut long output silently;
- create_spreadsheet turned 0912345678 into 912345678, 「1,2,3」 into 123 and
  「=== 小計 ===」 into a formula, failed its own read-back on a good file, and a
  single \\x0c made a whole .docx fail;
- a PDF numbered every item 「1.」 and paired MSung-Light with a Simplified CMap;
- slides dropped bullets / cards / chart data without a word;
- remove_background called 1% and 100% removed a verified cut-out, and ignored
  the EXIF rotation of a phone photo.
"""

from __future__ import annotations

import os
import sys
import time
import types

import pytest

from app import paths
from app.files import document_reader, service
from app.tools import code_exec, documents, media, office


# ── text encodings ───────────────────────────────────────────────────────────

def test_a_cp950_csv_from_excel_is_read_as_chinese(tmp_path):
    p = tmp_path / "房價.csv"
    p.write_bytes("地區,平均房價\r\n楊梅,1234\r\n".encode("cp950"))
    op = document_reader.read_document(str(p))
    assert op.ok and op.data["encoding"] == "cp950"
    assert op.data["rows"] == [["地區", "平均房價"], ["楊梅", "1234"]]
    assert not op.data.get("encoding_uncertain")
    r = documents._read_doc({"path": str(p)})
    assert r.verified


@pytest.mark.parametrize("encoding,raw", [
    ("utf-8-sig", "名稱,數量\n蘋果,3\n".encode("utf-8-sig")),
    ("utf-16", "名稱,數量\n蘋果,3\n".encode("utf-16")),
    ("utf-8", "名稱,數量\n蘋果,3\n".encode("utf-8")),
])
def test_bom_and_utf8_csvs_still_read(tmp_path, encoding, raw):
    p = tmp_path / "a.csv"
    p.write_bytes(raw)
    op = document_reader.read_document(str(p))
    assert op.data["encoding"] == encoding
    assert op.data["rows"] == [["名稱", "數量"], ["蘋果", "3"]]


def test_a_cp950_text_file_is_read_as_chinese(tmp_path):
    p = tmp_path / "note.txt"
    p.write_bytes("報價單：冷氣安裝".encode("cp950"))
    op = service.read_text(str(p))
    assert op.ok and op.data["content"] == "報價單：冷氣安裝"
    assert op.data["encoding"] == "cp950" and not op.data.get("encoding_uncertain")


def test_bytes_no_encoding_explains_are_flagged_not_verified(tmp_path):
    p = tmp_path / "junk.csv"
    p.write_bytes(b"a,b\n\x80\xff\x80\xff,1\n")
    op = document_reader.read_document(str(p))
    assert op.ok and op.data["encoding_uncertain"] is True
    r = documents._read_doc({"path": str(p)})
    assert not r.verified and "亂碼" in r.summary


# ── Excel: every sheet ───────────────────────────────────────────────────────

def _two_sheet_workbook(path, rows_each=2):
    from openpyxl import Workbook

    wb = Workbook()
    first = wb.active
    first.title = "摘要"
    first.append(["項目", "金額"])
    for i in range(rows_each - 1):
        first.append([f"a{i}", i])
    second = wb.create_sheet("明細")
    second.append(["條款", "內容"])
    for i in range(rows_each - 1):
        second.append([f"第{i}條", "違約金 10 萬"])
    wb.active = 0
    wb.save(path)


def test_every_sheet_of_a_workbook_is_read_and_labelled(tmp_path):
    p = tmp_path / "合約.xlsx"
    _two_sheet_workbook(p)
    op = document_reader.read_document(str(p))
    d = op.data
    assert [s["name"] for s in d["sheets"]] == ["摘要", "明細"]
    assert d["row_count"] == 4 and d["truncated"] is False
    assert ["【工作表：明細】"] in d["rows"]
    assert ["第0條", "違約金 10 萬"] in d["rows"]


def test_a_sheet_beyond_the_row_budget_is_reported_not_silent(tmp_path):
    p = tmp_path / "big.xlsx"
    _two_sheet_workbook(p, rows_each=3)
    op = document_reader.read_document(str(p), max_rows=3)
    assert op.data["truncated"] is True
    assert op.data["skipped_sheets"] == ["明細"]
    r = documents._read_doc({"path": str(p)})
    assert "明細" in r.summary


# ── file_search_text ─────────────────────────────────────────────────────────

def test_search_reports_what_it_skipped_and_reads_every_sheet_and_encoding(tmp_path, monkeypatch):
    folder = tmp_path / "search"
    folder.mkdir()
    (folder / "a.txt").write_text("九月會議記錄", encoding="utf-8")
    (folder / "big.txt").write_text("報價" * 5000, encoding="utf-8")
    (folder / "quote.csv").write_bytes("品項,報價\n冷氣,35000\n".encode("cp950"))
    _two_sheet_workbook(folder / "合約.xlsx")
    monkeypatch.setattr(documents, "_TEXT_SEARCH_MAX_BYTES", 20_000)

    r = documents._search_text({"root": str(folder), "text": "違約金"})
    assert [m["name"] for m in r.data["matches"]] == ["合約.xlsx"], (r.summary, r.data)      # found on sheet 2

    r = documents._search_text({"root": str(folder), "text": "報價"})
    assert sorted(m["name"] for m in r.data["matches"]) == ["quote.csv"]
    assert "big.txt" in r.summary and "太大" in r.summary

    none = documents._search_text({"root": str(folder), "text": "不存在的字"})
    assert none.data["read_in_full"] == 3 and none.data["too_large_files"] == ["big.txt"]
    assert "完整看過的 3 個檔案" in none.summary and "太大" in none.summary
    assert "不代表沒有" in none.summary and "一个" not in none.summary


def test_search_does_not_claim_absence_from_a_half_read_file(tmp_path, monkeypatch):
    folder = tmp_path / "s2"
    folder.mkdir()
    (folder / "long.txt").write_text("x" * 50 + "目標", encoding="utf-8")
    real = document_reader.read_document

    def cut(path, **kw):
        op = real(path, **kw)
        op.data["content"] = op.data["content"][:10]
        op.data["truncated"] = True
        return op

    monkeypatch.setattr(document_reader, "read_document", cut)
    r = documents._search_text({"root": str(folder), "text": "目標"})
    assert r.data["read_in_full"] == 0 and r.data["partially_read_files"] == ["long.txt"]
    assert "沒有一個提到" not in r.summary and "無法說" in r.summary and not r.verified


# ── run_python ───────────────────────────────────────────────────────────────

def test_run_python_prints_traditional_simplified_and_emoji():
    r = code_exec._run_python({"code": "print('平均房價 1234 萬')\nprint('简体 😀')"})
    assert r.verified, r.data
    assert "平均房價 1234 萬" in r.data["stdout"]
    assert "简体 😀" in r.data["stdout"]


def _alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if not h:
        return False
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(h), 0) != 0
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def test_a_timeout_ends_the_whole_process_tree_on_time(tmp_path, monkeypatch):
    monkeypatch.setattr(code_exec, "_TIMEOUT", 2)
    pid_file = tmp_path / "child.pid"
    code = (
        "import subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(c.pid))\n"
        "print('started', flush=True)\n"
        "time.sleep(20)\n")
    started = time.monotonic()
    r = code_exec._run_python({"code": code})
    elapsed = time.monotonic() - started
    assert not r.success and r.error_type == "timeout"
    assert elapsed < 8, elapsed
    assert r.data["elapsed_s"] < 8 and "started" in r.data["stdout"]
    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 3
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(pid), "the grandchild outlived the timeout"


def test_long_output_is_marked_truncated_and_bounded_in_memory():
    code = "import sys\nsys.stdout.write('HEAD' + 'x' * 600000 + 'END')\n"
    r = code_exec._run_python({"code": code})
    assert r.verified
    assert r.data["stdout"].endswith("END") and "HEAD" not in r.data["stdout"]
    assert r.data["stdout_truncated"] is True and r.data["stdout_bytes"] > 600000
    assert "只保留最後" in r.summary
    short = code_exec._run_python({"code": "print('ok')"})
    assert short.data["stdout_truncated"] is False and "只保留" not in short.summary


# ── spreadsheet cells ────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("0912345678", "0912345678"), ("04595257", "04595257"), ("007", "007"),
    ("12345678901234567890", "12345678901234567890"),
    ("1,2,3", "1,2,3"), ("3,5", "3,5"), ("12,34", "12,34"),
    ("1,234", 1234), ("1,234,567.5", 1234567.5), ("90", 90), ("-3", -3),
    ("0", 0), ("0.5", 0.5), ("-0.25", -0.25), ("12.50", 12.5),
])
def test_only_a_real_number_becomes_a_number(raw, expected):
    got = office._cell(raw)
    assert got == expected and type(got) is type(expected)


def _xlsx(payload):
    r = office._create_spreadsheet(payload)
    assert r.success and r.verified, (r.error_type, r.summary)
    from openpyxl import load_workbook

    return r, load_workbook(r.data["local_path"])


def test_identifiers_and_equals_text_survive_into_the_file():
    r, wb = _xlsx({"title": "客戶", "headers": ["=名稱", "電話", "統編", "帳號", "備註", "合計"],
                   "rows": [["王", "0912345678", "04595257", "12345678901234567890",
                             "=== 小計 ===", {"formula": "=SUM(1,2)"}]]})
    ws = wb.active
    assert ws["A1"].value == "=名稱" and ws["A1"].data_type == "s"
    assert ws["B2"].value == "0912345678" and ws["C2"].value == "04595257"
    assert ws["D2"].value == "12345678901234567890"
    assert ws["E2"].value == "=== 小計 ===" and ws["E2"].data_type == "s"
    assert ws["F2"].value == "=SUM(1,2)" and ws["F2"].data_type == "f"


@pytest.mark.parametrize("payload,phrase", [
    ({"title": "空", "sheets": [{"name": "工作表1"}]}, "沒有任何內容"),
    ({"title": "尾", "rows": [["a", 1], [], ["", None]]}, "共 1 列資料"),
    ({"title": "範本", "headers": ["日期", "金額"], "rows": []}, "空白範本"),
    ({"title": "中空", "rows": [["a"], [], ["b"]]}, "共 2 列資料"),
])
def test_a_good_spreadsheet_passes_its_own_read_back(payload, phrase):
    r, _ = _xlsx(payload)
    assert phrase in r.summary


def test_a_failed_read_back_says_the_file_was_kept(monkeypatch):
    monkeypatch.setattr(office, "_filled_extent", lambda *_: [("x", 99, 99)])
    r = office._create_spreadsheet({"title": "壞", "rows": [["a"]]})
    assert r.error_type == "verification_failed" and "仍留在" in r.error_message
    assert os.path.exists(r.data["kept_path"])


def test_control_characters_do_not_sink_word_or_excel():
    r = office._create_document({"title": "報告", "body": "第一頁\x0c第二頁\x0b換行\n壞字\x01元"})
    assert r.success and r.verified, r.summary
    assert "1 個無法寫入" in r.summary                    # \x01 dropped; \x0b/\x0c are breaks
    from docx import Document

    text = "\n".join(p.text for p in Document(r.data["local_path"]).paragraphs)
    assert "第二頁" in text and "壞字元" in text
    r2, wb = _xlsx({"title": "表", "sheets": [{"name": "a/b:c", "rows": [["x\x0cy", "z\x02"]]}]})
    assert wb.active["A1"].value == "x\ny" and wb.active["B1"].value == "z"
    assert r2.summary.count("無法寫入") == 1


# ── PDF ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def no_chromium_pdf(monkeypatch):
    monkeypatch.setattr(office, "_create_pdf_playwright",
                        lambda *a, **k: pytest.fail("the Chromium PDF fallback must not run"))


def test_pdf_numbers_a_list_continuously_and_uses_the_traditional_cmap(no_chromium_pdf):
    blocks = [{"type": "number", "text": t} for t in ("第一步", "第二步", "第三步")]
    blocks += [{"type": "paragraph", "text": "中間"}, {"type": "number", "text": "重新開始"}]
    r = office._create_pdf({"title": "流程", "blocks": blocks})
    assert r.success and r.data["engine"] == "reportlab", r.summary
    raw = open(r.data["local_path"], "rb").read()
    assert b"/UniCNS-UCS2-H" in raw and b"UniGB-UCS2-H" not in raw
    from pypdf import PdfReader

    text = PdfReader(r.data["local_path"]).pages[0].extract_text()
    for label in ("1. 第一步", "2. 第二步", "3. 第三步", "1. 重新開始"):
        assert label.replace(" ", "") in text.replace(" ", ""), (label, text)


def test_pdf_says_when_it_left_out_emoji(no_chromium_pdf):
    r = office._create_pdf({"title": "表情", "body": "讚 👍 好"})
    assert r.success and "表情符號" in r.summary


def test_html_pdf_fallback_keeps_one_list():
    html = office._html_from_blocks("t", [{"type": "number", "text": "a"},
                                          {"type": "number", "text": "b"},
                                          {"type": "bullet", "text": "c"}])
    assert html.count("<ol>") == 1 and html.count("<ul>") == 1
    assert "<ol>\n<li>a</li>\n<li>b</li>\n</ol>" in html


# ── slides ───────────────────────────────────────────────────────────────────

def test_slides_continue_instead_of_dropping_content():
    from pptx import Presentation

    chart = {"type": "column", "categories": [f"c{i}" for i in range(14)],
             "series": [{"name": f"s{j}", "values": list(range(14))} for j in range(6)]}
    office._DECK_SENT_BACK["title:年報"] = __import__("time").time()   # (a deck of text is sent back once)
    r = office._create_presentation({"title": "年報", "slides": [
        {"title": "重點", "layout": "bullets", "bullets": [f"第{i}點" for i in range(12)]},
        {"title": "卡片", "layout": "cards", "bullets": [f"卡{i}" for i in range(6)]},
        {"title": "趨勢", "layout": "chart", "chart": chart}]})
    assert r.success, r.summary
    prs = Presentation(r.data["local_path"])
    assert len(prs.slides) == r.data["slide_count"] == 1 + 2 + 2 + 1
    texts = " ".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert all(f"第{i}點" in texts for i in range(12)) and all(f"卡{i}" in texts for i in range(6))
    ch = next(sh.chart for sh in prs.slides[-1].shapes if sh.has_chart)
    assert len(ch.plots[0].categories) == 14 and len(list(ch.series)) == 6
    assert "接續" in r.summary and not r.data["omitted"]


def test_a_chart_that_cannot_show_everything_says_so():
    r = office._create_presentation({"title": "比例", "slides": [
        {"title": "占比", "layout": "chart", "chart": {
            "type": "pie", "categories": ["a", "b"],
            "series": [{"name": "今年", "values": [1, 2]}, {"name": "去年", "values": [2, 1]}]}}]})
    assert r.success and "沒有放進簡報" in r.summary and r.data["omitted"]


# ── remove_background ────────────────────────────────────────────────────────

def _upload(name, arr, **save_kw):
    from PIL import Image

    paths.UPLOADS_PATH.mkdir(parents=True, exist_ok=True)
    p = paths.UPLOADS_PATH / name
    Image.fromarray(arr, "RGB").save(str(p), **save_kw)
    return p


@pytest.fixture
def no_ai(monkeypatch):
    monkeypatch.setattr(media, "_ai_available", lambda: False)


def test_a_busy_photo_is_not_called_a_cut_out(no_ai):
    import numpy as np

    rng = np.random.default_rng(1)
    p = _upload("busy.png", rng.integers(0, 256, (80, 80, 3), dtype=np.uint8))
    r = media._remove_background({"path": str(p), "mode": "solid"})
    assert not r.success and r.error_type == "background_not_separated"
    assert not r.verified


def test_a_blank_image_is_not_called_a_cut_out(no_ai):
    import numpy as np

    p = _upload("blank.png", np.full((50, 50, 3), 255, dtype=np.uint8))
    r = media._remove_background({"path": str(p)})
    assert not r.success and r.error_type == "background_not_separated"


def test_a_rotated_phone_photo_stays_upright(no_ai):
    import numpy as np
    from PIL import Image

    arr = np.full((60, 120, 3), 255, dtype=np.uint8)     # stored landscape 120x60
    arr[15:45, 40:80] = [200, 0, 0]
    exif = Image.Exif()
    exif[0x0112] = 6                                     # rotate 90° CW on display
    p = _upload("phone.jpg", arr, exif=exif.tobytes(), quality=95)
    r = media._remove_background({"path": str(p)})
    assert r.success and r.verified, r.summary
    assert Image.open(r.data["local_path"]).size == (60, 120)


def test_an_empty_ai_result_is_not_a_cut_out(monkeypatch):
    from PIL import Image
    import numpy as np

    fake = types.ModuleType("rembg")
    fake.remove = lambda img: Image.new("RGBA", img.size, (0, 0, 0, 0))
    monkeypatch.setitem(sys.modules, "rembg", fake)
    monkeypatch.setattr(media, "_ai_available", lambda: True)
    arr = np.full((50, 50, 3), 255, dtype=np.uint8)
    arr[10:40, 10:40] = [0, 0, 200]
    p = _upload("ai.png", arr)
    r = media._remove_background({"path": str(p), "mode": "ai"})
    assert not r.success and r.error_type == "background_not_separated"
    auto = media._remove_background({"path": str(p), "mode": "auto"})
    assert auto.success and auto.verified          # falls back to the solid method, which works


def test_file_read_does_not_verify_text_of_uncertain_encoding(tmp_path):
    """file_read passed the reader's encoding_uncertain flag through as verified."""
    from app.files import service
    from app.tools import files as file_tools

    op = service.FileOp(ok=True, data={"content": "???", "encoding_uncertain": True},
                        evidence=["encoding_uncertain"])
    result = file_tools._op_result(op, "已讀取檔案內容。")
    assert result.verified is False
    assert "亂碼" in result.summary
