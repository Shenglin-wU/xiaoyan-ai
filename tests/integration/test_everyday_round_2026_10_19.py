"""The everyday tools added on 2026-10-19, through the real executor on this machine:
exchange rates and 統一發票 (real network), PDF conversion through the installed Office,
PDF pages, QR codes, brightness, a scheduled shutdown that is cancelled at once, and
printing (handed to Windows only in a fake - a real test would print paper).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.agent import executor
from app.db import database
from app.tools import manifest


def _ws(tmp_path: Path) -> list[str]:
    d = tmp_path / "output"
    d.mkdir(parents=True, exist_ok=True)
    database.init_db()
    database.add_workspace("test-output", str(d), "output")
    return [str(d)]


def _record(tool: str, test: str) -> None:
    manifest.record([{"tool_name": tool, "test_name": test, "passed": True}])


def test_exchange_rate_and_invoice_numbers_are_read_for_real():
    r = executor.run_tool("exchange_rate", {"from_currency": "美金", "amount": 100})
    assert r.success and r.verified and r.data["to"] == "TWD" and 20 < r.data["rate"] < 50, r.summary
    _record("exchange_rate", "test_exchange_rate_and_invoice_numbers_are_read_for_real")

    listed = executor.run_tool("invoice_lottery", {})
    assert listed.success and listed.data["periods"], listed.summary
    special = listed.data["periods"][0]["special"]
    won = executor.run_tool("invoice_lottery", {"numbers": [special, "00000000"]})
    assert won.success and "特別獎" in won.summary, won.summary
    _record("invoice_lottery", "test_exchange_rate_and_invoice_numbers_are_read_for_real")


def test_office_pictures_and_text_become_pdfs(tmp_path):
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image
    from pypdf import PdfReader

    roots = _ws(tmp_path)
    out = Path(roots[0])
    doc = Document()
    doc.add_paragraph("小言轉檔測試")
    doc.save(out / "通知.docx")
    wb = Workbook()
    wb.active["A1"] = "金額"
    wb.save(out / "表.xlsx")
    Image.new("RGB", (400, 300), "white").save(out / "a.png")
    Image.new("RGB", (400, 300), "gray").save(out / "b.jpg")
    (out / "說明.txt").write_text("第一行\n第二行", encoding="utf-8")

    office = subprocess.run(["reg", "query", r"HKCR\Word.Application"], capture_output=True).returncode == 0
    cases = [("path", str(out / "說明.txt")), ("paths", [str(out / "a.png"), str(out / "b.jpg")])]
    if office:
        cases += [("path", str(out / "通知.docx")), ("path", str(out / "表.xlsx"))]
    for key, value in cases:
        r = executor.run_tool("convert_to_pdf", {key: value}, allowed_roots=roots)
        assert r.success and r.verified, (value, r.error_type, r.summary)
        assert len(PdfReader(r.data["local_path"]).pages) >= 1
    _record("convert_to_pdf", "test_office_pictures_and_text_become_pdfs")


def test_pdf_pages_are_split_kept_deleted_rotated_and_drawn(tmp_path):
    from pypdf import PdfReader, PdfWriter

    roots = _ws(tmp_path)
    src = Path(roots[0]) / "三頁.pdf"
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=300, height=400)
    with open(src, "wb") as f:
        w.write(f)
    split = executor.run_tool("pdf_tools", {"path": str(src), "operation": "split"}, allowed_roots=roots)
    assert split.success and len(split.data["files"]) == 3
    keep = executor.run_tool("pdf_tools", {"path": str(src), "operation": "keep", "pages": "1,3"}, allowed_roots=roots)
    assert len(PdfReader(keep.data["local_path"]).pages) == 2
    drop = executor.run_tool("pdf_tools", {"path": str(src), "operation": "delete", "pages": "2"}, allowed_roots=roots)
    assert len(PdfReader(drop.data["local_path"]).pages) == 2
    rot = executor.run_tool("pdf_tools", {"path": str(src), "operation": "rotate", "pages": "1", "degrees": 90},
                            allowed_roots=roots)
    assert PdfReader(rot.data["local_path"]).pages[0].rotation == 90
    imgs = executor.run_tool("pdf_tools", {"path": str(src), "operation": "to_images", "pages": "2"},
                             allowed_roots=roots)
    assert imgs.success and Path(imgs.data["local_path"]).suffix == ".png"
    _record("pdf_tools", "test_pdf_pages_are_split_kept_deleted_rotated_and_drawn")


def test_a_qr_code_and_an_iphone_photo_are_read(tmp_path):
    import segno
    from PIL import Image

    roots = _ws(tmp_path)
    out = Path(roots[0])
    segno.make("https://twfzai.com/").save(str(out / "qr.png"), scale=8)
    r = executor.run_tool("read_qr_code", {"path": str(out / "qr.png")}, allowed_roots=roots)
    assert r.success and r.data["contents"] == ["https://twfzai.com/"], r.summary
    _record("read_qr_code", "test_a_qr_code_and_an_iphone_photo_are_read")

    from pillow_heif import register_heif_opener

    register_heif_opener()
    Image.new("RGB", (320, 240), "orange").save(out / "iphone.heic", format="HEIF")
    jpg = executor.run_tool("image_edit", {"path": str(out / "iphone.heic"), "operation": "convert",
                                           "format": "jpg"}, allowed_roots=roots)
    assert jpg.success and Path(jpg.data["local_path"]).suffix == ".jpg", jpg.summary


def test_brightness_is_read_or_honestly_unsupported():
    r = executor.run_tool("screen_brightness", {})
    assert r.success or r.error_type == "brightness_unsupported", r.summary
    _record("screen_brightness", "test_brightness_is_read_or_honestly_unsupported")


def test_a_scheduled_shutdown_is_cancelled():
    r = executor.run_tool("system_power", {"action": "shutdown", "after_minutes": 600}, confirmed=True)
    try:
        assert r.success and r.verified, r.summary
    finally:
        c = executor.run_tool("system_power", {"action": "cancel"})
    assert c.success and c.data.get("had_schedule") is True, c.summary
    _record("system_power", "test_a_scheduled_shutdown_is_cancelled")


def test_printing_hands_the_file_to_windows(tmp_path, monkeypatch):
    from app.tools import pdf_print

    roots = _ws(tmp_path)
    f = Path(roots[0]) / "印.txt"
    f.write_text("x", encoding="utf-8")
    handed = []
    monkeypatch.setattr(pdf_print.os, "startfile", lambda p, verb: handed.append((p, verb)), raising=False)
    counts = iter([0] + [1] * 30)
    monkeypatch.setattr(pdf_print, "_queue_jobs", lambda: next(counts))
    r = executor.run_tool("print_file", {"path": str(f)}, confirmed=True, allowed_roots=roots)
    assert r.success and r.verified and handed == [(str(f), "print")], r.summary
    missing = executor.run_tool("print_file", {"path": str(Path(roots[0]) / "沒有.pdf")}, confirmed=True,
                                allowed_roots=roots)
    assert not missing.success and missing.error_type == "file_not_found"
    _record("print_file", "test_printing_hands_the_file_to_windows")


def test_air_quality_and_a_short_screen_recording():
    air = executor.run_tool("air_quality", {"place": "桃園"})
    assert air.success and air.verified and air.data["aqi"] >= 0, air.summary
    _record("air_quality", "test_air_quality_and_a_short_screen_recording")

    rec = executor.run_tool("screen_record", {"seconds": 3})
    try:
        assert rec.success and rec.verified and rec.data["frames"] > 10, rec.summary
        import av

        with av.open(rec.data["local_path"]) as box:
            assert box.streams.video[0].frames > 10 or box.duration
    finally:
        Path(rec.data.get("local_path") or "").unlink(missing_ok=True)
    _record("screen_record", "test_air_quality_and_a_short_screen_recording")


def test_a_program_is_removed_and_checked_gone():
    from app.system import app_installer

    if not app_installer.available():
        pytest.skip("no winget")
    put = app_installer.install("jqlang.jq")
    assert put.get("ok"), put
    r = executor.run_tool("app_uninstall", {"package_id": "jqlang.jq", "name": "jq"}, confirmed=True)
    assert r.success and r.verified, r.summary
    assert not app_installer.is_installed("jqlang.jq")
    missing = executor.run_tool("app_uninstall", {"name": "完全不存在的程式名稱"}, confirmed=True)
    assert not missing.success and missing.error_type == "not_installed"
    _record("app_uninstall", "test_a_program_is_removed_and_checked_gone")


def test_a_folder_size_counts_its_subfolders(tmp_path):
    roots = _ws(tmp_path)
    out = Path(roots[0])
    (out / "sub").mkdir()
    (out / "a.bin").write_bytes(b"x" * 1000)
    (out / "sub" / "b.bin").write_bytes(b"y" * 3000)
    r = executor.run_tool("file_get_info", {"path": str(out)}, allowed_roots=roots)
    assert r.success and r.data["total_size"] >= 4000 and r.data["file_count"] >= 2
    assert r.data["biggest_subfolders"][0]["name"] == "sub"


def test_a_pdf_is_compressed_into_a_new_smaller_file(tmp_path):
    import numpy as np
    from PIL import Image
    from pypdf import PdfReader

    roots = _ws(tmp_path)
    src = Path(roots[0]) / "大.pdf"
    noise = (np.random.default_rng(1).random((1600, 1200, 3)) * 255).astype("uint8")
    Image.fromarray(noise).save(src, "PDF", resolution=200, quality=100)
    r = executor.run_tool("pdf_tools", {"path": str(src), "operation": "compress", "quality": 40},
                          allowed_roots=roots)
    assert r.success and r.verified and r.data["after"] < r.data["before"], r.summary
    assert len(PdfReader(r.data["local_path"]).pages) == 1
    _record("pdf_tools", "test_a_pdf_is_compressed_into_a_new_smaller_file")


def test_a_startup_program_is_switched_off_and_on_again():
    import winreg

    from app.agent import safety
    from app.tools import startup_apps

    name = "XiaoyanStartupTest"
    group = ["XiaoyanStartupTest_A1", "XiaoyanStartupTest_B2"]
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, startup_apps._RUN, 0, winreg.KEY_SET_VALUE) as k:
        for each in [name, *group]:
            winreg.SetValueEx(k, each, 0, winreg.REG_SZ, r"C:\Windows\System32\notepad.exe")
    try:
        listed = executor.run_tool("startup_apps", {"action": "list"})
        assert listed.success and name in listed.summary
        off = executor.run_tool("startup_apps", {"action": "disable", "name": name}, confirmed=True)
        assert off.success and off.verified and off.data["changed"] == [name], off.summary
        on = executor.run_tool("startup_apps", {"action": "enable", "name": name}, confirmed=True)
        assert on.success and on.verified and on.data["changed"] == [name], on.summary
        # Several at once: ONE question that names them, one call (2026-11-05: the owner
        # answered 「繼續」 to the same generic question once per program).
        args = {"action": "disable", "name": "XiaoyanStartupTest_", "all_matching": True}
        verdict = safety.evaluate("startup_apps", args)
        assert verdict["requires_confirmation"]
        assert all(g in verdict["summary"] for g in group) and "這 2 個" in verdict["summary"], verdict
        both = executor.run_tool("startup_apps", args, confirmed=True)
        assert both.success and both.verified and sorted(both.data["changed"]) == group, both.summary
        states = {e["name"]: e["enabled"] for e in startup_apps.list_entries()}
        assert states[name] is True and not any(states[g] for g in group)
    finally:
        for each in [name, *group]:
            for sub in (startup_apps._RUN, startup_apps._APPROVED + r"\Run"):
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_SET_VALUE) as k:
                        winreg.DeleteValue(k, each)
                except OSError:
                    pass
    _record("startup_apps", "test_a_startup_program_is_switched_off_and_on_again")


@pytest.mark.skipif(not __import__("os").environ.get("XIAOYAN_LIVE_WEB"),
                    reason="makes a real song in the owner's signed-in Gemini app; run with XIAOYAN_LIVE_WEB=1")
def test_a_sung_song_is_made_by_the_owners_gemini_and_saved(monkeypatch):
    from app.browser import runtime_router

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")   # the owner's signed-in Chrome

    before = {t.get("title") for t in runtime_router.execute("list_tabs", {}).get("tabs", [])}
    r = executor.run_tool("make_song", {"about": "小言測試：雨天的咖啡店，輕柔的流行歌，女聲，30 秒"})
    try:
        if r.success:
            path = Path(r.data["local_path"])
            assert r.verified and path.suffix.lower() == ".mp3" and path.stat().st_size > 100_000
        else:
            # A free account's daily song limit: Gemini's own words are passed on, never a
            # vague failure and never a fake file.
            assert r.error_type == "not_offered" and "Gemini" in r.summary and "「" in r.summary, r.summary
    finally:
        for t in runtime_router.execute("list_tabs", {}).get("tabs", []):
            if t.get("title") not in before and "Gemini" in str(t.get("title")):
                runtime_router.execute("close_named_tab", {"title": t.get("title")})
    _record("make_song", "test_a_sung_song_is_made_by_the_owners_gemini_and_saved")


def test_the_free_picture_service_draws_when_gemini_cannot(monkeypatch):
    from app.agent.providers import image_gen

    monkeypatch.setattr(image_gen, "_generate_gemini", lambda *a, **k: {"ok": False, "error": "http_429"})
    got = image_gen.generate("a bowl of beef noodle soup on a wooden table, photo", aspect="9:16")
    assert got.get("ok") and got.get("source") == "pollinations" and got["png"][:4] == b"\x89PNG", got
    _record("create_image", "test_the_free_picture_service_draws_when_gemini_cannot")
