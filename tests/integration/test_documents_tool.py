"""file_read_document integration test — extract real Word/Excel/PDF/CSV content
through the registry/executor, and record the manifest so the tool is exposed.

Every file is a REAL document built in the test (a .docx via the OOXML zip layout,
a .xlsx via openpyxl, a hand-assembled text PDF, a .csv), so the evidence is real
extraction, not a mock. The path is registered as an authorized output workspace
so the workspace gate passes.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import openpyxl

from app.agent import executor
from app.db import database
from app.tools import manifest


def _run(path):
    return executor.run_tool("file_read_document", {"path": str(path)}, confirmed=False)


def _make_docx(path: Path, paragraphs):
    W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)


def _make_pdf(path: Path, text: str):
    """A minimal one-page PDF with extractable text and a correct xref table."""
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    ]
    stream = b"BT /F1 24 Tf 72 700 Td (" + text.encode("latin-1") + b") Tj ET"
    objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref_pos = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
            % (len(objs) + 1, xref_pos))
    path.write_bytes(bytes(out))


def test_read_word_excel_pdf_csv_and_record_manifest(tmp_path):
    # authorize the temp dir as an output workspace so the read gate passes
    database.add_workspace("test_ws", str(tmp_path), "output")

    # --- Word ---
    docx = tmp_path / "report.docx"
    _make_docx(docx, ["小言文件測試", "第二段內容"])
    r = _run(docx)
    assert r.success and r.executed and r.verified
    assert r.data["kind"] == "word"
    assert "小言文件測試" in r.data["text"] and "第二段內容" in r.data["text"]
    assert "docx_extracted" in r.verification_evidence

    # --- Excel ---
    xlsx = tmp_path / "sheet.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["名稱", "數量"])
    ws.append(["蘋果", 12])
    ws.append(["香蕉", 8])
    wb.save(xlsx)
    r = _run(xlsx)
    assert r.success and r.verified
    assert r.data["kind"] == "excel" and r.data["row_count"] == 3
    assert r.data["rows"][0] == ["名稱", "數量"]
    assert r.data["rows"][1] == ["蘋果", 12]

    # --- PDF ---
    pdf = tmp_path / "doc.pdf"
    _make_pdf(pdf, "Hello Xiaoyan 123")
    r = _run(pdf)
    assert r.success and r.verified
    assert r.data["kind"] == "pdf" and r.data["page_count"] == 1
    assert "Hello Xiaoyan 123" in r.data["text"]

    # --- CSV ---
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("a,b,c\n1,2,3\n4,5,6\n", encoding="utf-8")
    r = _run(csv_path)
    assert r.success and r.verified
    assert r.data["kind"] == "csv" and r.data["row_count"] == 3
    assert r.data["rows"][1] == ["1", "2", "3"]

    manifest.record([{"tool_name": "file_read_document",
                      "test_name": "test_read_word_excel_pdf_csv_and_record_manifest",
                      "passed": True}])


def test_corrupt_and_unsupported_are_honest(tmp_path):
    database.add_workspace("test_ws", str(tmp_path), "output")
    # a .docx that is not a real zip -> honest parse error, not a crash/fake success
    bad = tmp_path / "broken.docx"
    bad.write_text("not a real docx", encoding="utf-8")
    r = _run(bad)
    assert not r.success and r.error_type == "document_parse_error"

    # an unsupported binary type -> honest, not faked
    png = tmp_path / "pic.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    r = _run(png)
    assert not r.success
