"""zip, unzip, merge PDFs, edit a photo, sort by month - through the real executor,
in real temporary workspaces. Each writes a NEW file; nothing is overwritten.
"""

from __future__ import annotations

import os
import time
import zipfile
from pathlib import Path

from app.agent import executor
from app.db import database
from app.tools import manifest


def _run(name, args, confirmed=False, roots=None):
    return executor.run_tool(name, args, confirmed=confirmed, allowed_roots=roots)


def _ws(tmp_path: Path, level: str) -> str:
    d = tmp_path / level
    d.mkdir(parents=True, exist_ok=True)
    database.init_db()
    database.add_workspace(f"test-{level}", str(d), level)
    return str(d)


def test_zip_unzip_merge_and_edit_write_new_files(tmp_path):
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    out = Path(_ws(tmp_path, "output"))
    roots = [str(out)]
    (out / "a.txt").write_text("甲", encoding="utf-8")
    (out / "b.txt").write_text("乙", encoding="utf-8")

    z = _run("file_zip", {"paths": [str(out / "a.txt"), str(out / "b.txt")], "name": "兩個檔"}, roots=roots)
    assert z.success and z.verified, (z.error_type, z.data)
    archive = Path(z.data["local_path"])
    assert archive.exists() and sorted(zipfile.ZipFile(archive).namelist()) == ["a.txt", "b.txt"]

    u = _run("file_unzip", {"path": str(archive)}, roots=roots)
    assert u.success and u.verified, (u.error_type, u.data)
    assert (Path(u.data["path"]) / "a.txt").read_text(encoding="utf-8") == "甲"

    pdfs = []
    for name, pages in (("one.pdf", 1), ("two.pdf", 2)):
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=200, height=200)
        with open(out / name, "wb") as fh:
            writer.write(fh)
        pdfs.append(str(out / name))
    m = _run("pdf_merge", {"paths": pdfs}, roots=roots)
    assert m.success and m.verified, (m.error_type, m.data)
    assert len(PdfReader(m.data["local_path"]).pages) == 3
    assert len(PdfReader(pdfs[0]).pages) == 1, "the source must not change"

    photo = out / "photo.png"
    Image.new("RGB", (80, 40), (200, 30, 30)).save(photo)
    g = _run("image_edit", {"path": str(photo), "operation": "grayscale"}, roots=roots)
    assert g.success and g.verified, (g.error_type, g.data)
    assert Image.open(g.data["local_path"]).mode == "L" and Image.open(photo).mode == "RGB"
    r = _run("image_edit", {"path": str(photo), "operation": "resize", "width": 40}, roots=roots)
    assert r.success and r.verified and Image.open(r.data["local_path"]).size == (40, 20)

    manifest.record([{"tool_name": t, "test_name": "test_zip_unzip_merge_and_edit_write_new_files",
                      "passed": True} for t in ("file_zip", "file_unzip", "pdf_merge", "image_edit")])


def test_organizing_by_month_asks_first_then_moves(tmp_path):
    from PIL import Image

    folder = Path(_ws(tmp_path, "organize"))
    stamps = {"old.jpg": (2025, 3), "new.jpg": (2026, 9)}
    for name, (year, month) in stamps.items():
        path = folder / name
        Image.new("RGB", (10, 10)).save(path)
        moment = time.mktime((year, month, 15, 12, 0, 0, 0, 0, -1))
        os.utime(path, (moment, moment))
    (folder / "notes.txt").write_text("stay", encoding="utf-8")

    pending = _run("file_organize_by_date", {"folder": str(folder)}, roots=[str(folder)])
    assert not pending.success and pending.needs_confirmation
    assert (folder / "old.jpg").exists(), "unconfirmed, nothing may move"

    done = _run("file_organize_by_date", {"folder": str(folder)}, confirmed=True, roots=[str(folder)])
    assert done.success and done.verified, (done.error_type, done.data)
    assert (folder / "2025-03" / "old.jpg").exists() and (folder / "2026-09" / "new.jpg").exists()
    assert (folder / "notes.txt").exists(), "only photos were asked for"

    manifest.record([{"tool_name": "file_organize_by_date",
                      "test_name": "test_organizing_by_month_asks_first_then_moves", "passed": True}])
