"""file_read_document on a real presentation, and on .doc / .xls / .ppt through the real
office suite on this computer (hidden, no window): the old file is made here by that
same suite, read back through the tool, and nothing is left running or on disk.

Skipped where no Microsoft Office is installed: the hand-over to WPS / LibreOffice is
covered by the unit tests with stand-ins.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.agent import executor
from app.db import database
from app.files import office_suites
from app.tools import registry


def _ws(tmp_path) -> list[str]:
    root = tmp_path / "ws"
    root.mkdir()
    database.init_db()
    database.add_workspace("test-read", str(root), "organize")
    return [str(root)]


def _registered(progid: str) -> bool:
    return subprocess.run(["reg", "query", "HKCR\\" + progid], capture_output=True).returncode == 0


def _save_as(progid: str, kind: str, src: Path, dest: Path, code: int) -> None:
    """The suite itself writes the old format (hidden), as an owner's old file was."""
    import threading

    failed: list[str] = []

    def work() -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        app = doc = None
        try:
            app = comtypes.client.CreateObject(progid, dynamic=True)
            shelf = getattr(app, office_suites._SHELF[kind])
            ours = office_suites._started_by_us(app, shelf)
            if kind != "slides":
                app.DisplayAlerts = False if kind == "excel" else 0
            doc = shelf.Open(str(src), True, False, False) if kind == "slides" else shelf.Open(str(src))
            doc.SaveAs(str(dest), code)
            doc.Close(False) if kind == "excel" else doc.Close()
            if ours:
                app.Quit()
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{type(exc).__name__}: {exc}")
        finally:
            doc = app = None
            import gc

            gc.collect()
            comtypes.CoUninitialize()

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(120)
    if failed or t.is_alive() or not dest.exists():
        pytest.skip(f"this computer's {progid} could not write the old format: {failed or 'timeout'}")


def _deck(path: Path) -> Path:
    from pptx import Presentation

    prs = Presentation()
    first = prs.slides.add_slide(prs.slide_layouts[1])
    first.shapes.title.text = "第三季業績"
    first.placeholders[1].text = "成交 12 件"
    first.notes_slide.notes_text_frame.text = "記得提到新人"
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = "下一步"
    prs.save(path)
    return path


def test_a_presentation_is_read_through_the_tool(tmp_path):
    registry.ensure_loaded()
    roots = _ws(tmp_path)
    deck = _deck(Path(roots[0]) / "季報.pptx")
    r = executor.run_tool("file_read_document", {"path": str(deck)}, allowed_roots=roots)
    assert r.success and r.verified, (r.error_type, r.error_message)
    assert r.data["kind"] == "slides" and r.data["page_count"] == 2
    assert "【第 1 張】第三季業績" in r.data["text"] and "（備忘稿）記得提到新人" in r.data["text"]
    assert "共 2 張投影片" in r.summary


@pytest.mark.parametrize("progid, kind, old, code", [
    ("Word.Application", "word", ".doc", 0),             # wdFormatDocument (97-2003)
    ("Excel.Application", "excel", ".xls", 56),          # xlExcel8
    ("PowerPoint.Application", "slides", ".ppt", 1),     # ppSaveAsPresentation (97-2003)
])
def test_an_old_format_is_read_through_this_computers_office(tmp_path, progid, kind, old, code):
    if not _registered(progid):
        pytest.skip(f"{progid} is not installed here")
    registry.ensure_loaded()
    roots = _ws(tmp_path)
    folder = Path(roots[0])
    if kind == "word":
        from docx import Document

        doc = Document()
        doc.add_paragraph("協議書：雙方同意延後交屋。")
        modern = folder / "協議書.docx"
        doc.save(modern)
    elif kind == "excel":
        from openpyxl import Workbook

        wb = Workbook()
        wb.active.append(["項次", "社區名稱"])
        wb.active.append([1, "智富城"])
        modern = folder / "聯絡表.xlsx"
        wb.save(modern)
    else:
        modern = _deck(folder / "舊簡報.pptx")
    legacy = modern.with_suffix(old)
    _save_as(progid, kind, modern, legacy, code)
    before = legacy.read_bytes()

    r = executor.run_tool("file_read_document", {"path": str(legacy)}, allowed_roots=roots)
    assert r.success and r.verified, (r.error_type, r.error_message)
    assert r.data["read_with"] in ("Office", "WPS", "LibreOffice")
    held = r.data.get("text") or str(r.data.get("rows"))
    assert {"word": "雙方同意延後交屋", "excel": "智富城", "slides": "第三季業績"}[kind] in held
    assert legacy.read_bytes() == before                       # the owner's file is untouched
    assert sorted(p.name for p in folder.iterdir()) == sorted([modern.name, legacy.name])   # no copy left beside it
