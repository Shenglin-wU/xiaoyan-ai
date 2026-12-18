"""create_pdf with `source` through the real executor, in a temporary workspace.

「把 report.docx 轉成 PDF」 had no conversion: the model had to read the file and copy
every paragraph into `body` itself, and with nothing read it wrote a placeholder as the
whole PDF. The tool now reads the original and writes the PDF beside it.
"""

from __future__ import annotations

import pytest
from docx import Document

from app.agent import executor
from app.db import database
from app.tools import manifest, office

pytestmark = pytest.mark.skipif(not office._pdf_available(), reason="PDF generator required")


def _workspace(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    database.init_db()
    database.add_workspace(f"test-{name}", str(folder), "output")
    return folder, [str(folder)]


def test_a_word_file_becomes_a_pdf_beside_it(tmp_path):
    folder, roots = _workspace(tmp_path, "convert")
    doc = Document()
    doc.add_heading("九月營運報告", level=1)
    for i in range(1, 41):
        doc.add_paragraph(f"第 {i} 段：本月營收成長，客戶回饋良好。")
    doc.save(folder / "report.docx")

    r = executor.run_tool("create_pdf", {"source": str(folder / "report.docx")}, allowed_roots=roots)
    assert r.success and r.verified, (r.error_type, r.summary)
    pdf = folder / "report.pdf"
    assert pdf.exists() and r.data["local_path"] == str(pdf)
    assert "只帶過文字" in r.summary and str(folder) in r.summary

    from pypdf import PdfReader
    text = "".join((p.extract_text() or "") for p in PdfReader(str(pdf)).pages)
    assert "九月營運報告" in text and "第 1 段" in text and "第 40 段" in text

    again = executor.run_tool("create_pdf", {"source": str(folder / "report.docx")}, allowed_roots=roots)
    assert again.success and again.data["local_path"] != str(pdf)   # never overwrites

    manifest.record([{"tool_name": "create_pdf",
                      "test_name": "test_a_word_file_becomes_a_pdf_beside_it", "passed": True}])


def test_what_cannot_be_converted_is_said_honestly(tmp_path):
    folder, roots = _workspace(tmp_path, "refuse")
    (folder / "already.pdf").write_bytes(b"%PDF-1.4")
    (folder / "sheet.xlsx").write_bytes(b"PK")
    (folder / "empty.txt").write_text("   \n", encoding="utf-8")

    def run(name):
        return executor.run_tool("create_pdf", {"source": str(folder / name)}, allowed_roots=roots)

    assert run("already.pdf").error_type == "already_pdf"
    assert run("sheet.xlsx").error_type == "unsupported_source"
    assert run("missing.docx").error_type == "not_found"
    empty = run("empty.txt")
    assert not empty.success and not list(folder.glob("empty*.pdf"))
