"""The owner's three reports (2026-11-09).

1. A user asked about 楊梅區中正路's real prices, then gave 小言 the survey sheet of a 民生路
   property and asked it to write the selling points - written from 中正路. Two causes: the
   ＋ button uploaded the file but never attached it to the next message, and every request
   inherited the last street said in the conversation.
2. 「我希望使用者把檔案拉到對話框就可以上傳」 - files dropped on the panel are attached.
3. 「使用者圈選只能圈選到一半文字，下方文字要重新選」 - a structured reply was one text widget
   per line, so a drag stopped at the end of the first.
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from types import SimpleNamespace

import pytest

from app.agent import attachments, understanding
from app.orb import app as orb_app
from app.orb.app import BubbleChat, ChatPanel

HISTORY = [{"role": "user", "content": "幫我查桃園市楊梅區中正路的實價登錄"},
           {"role": "assistant", "content": "中正路近一年成交均價約每坪 25 萬"}]
NOTE = ("\n\n（我上傳了以下檔案，請你用工具讀取它們來回答：\n"
        "- 物件資料調查表.docx（檔案，路徑：C:\\data\\物件資料調查表.docx））")


# ── 1. the street said before stays with the lookups ─────────────────────────────

@pytest.mark.parametrize("said", ["幫我打特色", "幫我寫這個物件的特色", "幫我打特色" + NOTE])
def test_writing_does_not_inherit_the_street_said_before(said):
    entities = understanding.understand(said, {"history": HISTORY}).get("entities") or {}
    assert entities.get("road") != "中正路" and "中正路" not in str(entities.get("location_text") or "")


@pytest.mark.parametrize("said", ["查中正路大樓均價", "那附近的成交價呢", "幫我查一下實價登錄"])
def test_a_lookup_still_keeps_the_place(said):
    entities = understanding.understand(said, {"history": HISTORY}).get("entities") or {}
    assert entities.get("road") == "中正路"


def test_the_model_is_told_the_files_are_the_subject():
    note = attachments.loop_note("幫我打特色" + NOTE)
    assert "以檔案為準" in note and "不要沿用前面對話" in note


# ── 2. files attached to the next message ────────────────────────────────────────

class _Panel:
    attach_files = ChatPanel.attach_files
    _attached = ChatPanel._attached
    take_attachment_note = ChatPanel.take_attachment_note
    _IMAGE_SUFFIXES = ChatPanel._IMAGE_SUFFIXES
    MAX_ATTACH = ChatPanel.MAX_ATTACH

    def __init__(self):
        self._pending, self.lines, self.conv_id = [], [], "orb"

    def _add(self, who, text):
        self.lines.append(text)

    def show(self):
        pass

    def after(self, ms, fn):
        fn()

    def _render_pending(self, thumb=None):
        pass

    def clear_captures(self):
        self._pending = []


def test_dropped_or_picked_files_go_with_the_next_message(monkeypatch, tmp_path):
    doc, pic = tmp_path / "民生路調查表.docx", tmp_path / "外觀.jpg"
    doc.write_bytes(b"x"), pic.write_bytes(b"x")
    monkeypatch.setattr(orb_app, "_upload_file",
                        lambda path, cid: {"ok": True, "name": path.split("\\")[-1].split("/")[-1],
                                           "path": "C:/up/" + path.replace("\\", "/").split("/")[-1]})
    monkeypatch.setattr(orb_app.threading, "Thread", lambda target, daemon=True: SimpleNamespace(start=target))
    panel = _Panel()
    panel.attach_files([str(doc), str(pic), str(tmp_path)])           # a folder is said, not sent
    assert [p["kind"] for p in panel._pending] == ["file", "image"]
    assert any("資料夾不能直接附上" in line for line in panel.lines)
    note = panel.take_attachment_note()
    said, files = attachments.split("幫我打特色" + note)
    assert said == "幫我打特色" and [f["kind"] for f in files] == ["file", "image"]
    assert files[0]["path"].endswith("民生路調查表.docx") and not panel._pending


def test_a_circled_area_keeps_its_own_wording():
    panel = _Panel()
    panel._pending = [{"name": "cap.png", "path": "C:/up/cap.png", "kind": "capture"}]
    assert "我圈選了以下畫面" in panel.take_attachment_note()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows drag-and-drop")
def test_a_drop_on_the_panel_hands_over_the_paths():
    import ctypes
    from ctypes import wintypes

    from app.orb import file_drop

    root = tk.Tk()
    root.geometry("200x100+-3000+-3000")
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.geometry("200x100+-3000+-3000")
    tk.Text(top).pack()
    got = []
    root.update()
    try:
        assert file_drop.enable(top, got.extend)
        paths = [r"C:\data\民生路物件資料調查表.docx", r"C:\data\照片.jpg"]
        blob = ("\0".join(paths) + "\0\0").encode("utf-16-le")

        class DROPFILES(ctypes.Structure):
            _fields_ = [("pFiles", wintypes.DWORD), ("pt", wintypes.POINT),
                        ("fNC", wintypes.BOOL), ("fWide", wintypes.BOOL)]

        k32 = ctypes.windll.kernel32
        k32.GlobalAlloc.restype = k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
        h = k32.GlobalAlloc(0x0042, ctypes.sizeof(DROPFILES) + len(blob))
        ptr = k32.GlobalLock(h)
        df = DROPFILES.from_address(ptr)
        df.pFiles, df.fWide = ctypes.sizeof(DROPFILES), True
        ctypes.memmove(ptr + ctypes.sizeof(DROPFILES), blob, len(blob))
        k32.GlobalUnlock(h)
        hwnd = ctypes.windll.user32.GetAncestor(wintypes.HWND(int(top.winfo_id())), 2)
        # Unit tests stub PostMessage / SendMessage (never drive the real desktop): the
        # window's own procedure is called the way Windows delivers WM_DROPFILES.
        u32 = ctypes.WinDLL("user32")
        u32.GetWindowLongPtrW.restype = ctypes.c_void_p
        u32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
        u32.CallWindowProcW.restype = ctypes.c_ssize_t
        u32.CallWindowProcW.argtypes = (ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                        wintypes.LPARAM)
        proc = u32.GetWindowLongPtrW(hwnd, file_drop.GWLP_WNDPROC)
        u32.CallWindowProcW(proc, hwnd, file_drop.WM_DROPFILES, h, 0)
        end = time.time() + 1.5
        while time.time() < end and not got:
            root.update()
            time.sleep(0.02)
        assert got == paths
    finally:
        root.destroy()


# ── 3. one drag selects the whole reply ───────────────────────────────────────────

def test_one_drag_selects_a_whole_structured_reply():
    root = tk.Tk()
    root.geometry("420x600+-3000+-3000")
    try:
        chat = BubbleChat(root, "#FFFFFF")
        chat.pack(fill="both", expand=True)
        lines = [("title", "民生路物件特色"), ("text", "採光好、格局方正。"),
                 ("check", "近楊梅火車站，通勤方便，每天上下班省下不少時間。"), ("bullet", "管理費每月 1,800 元"),
                 ("text", "有興趣可以約時間看屋。")]
        chat.add("", "bot", rich=lines)
        root.update()
        texts = []

        def walk(w):
            for child in w.winfo_children():
                if isinstance(child, tk.Text):
                    texts.append(child)
                walk(child)

        walk(chat.inner)
        assert len(texts) == 1                                        # was one per line
        body = texts[0]
        end = body.bbox("end-1c")
        body.event_generate("<ButtonPress-1>", x=2, y=4)
        body.event_generate("<B1-Motion>", x=end[0] + end[2] + 2, y=end[1] + 2)
        body.event_generate("<ButtonRelease-1>", x=end[0] + end[2] + 2, y=end[1] + 2)
        root.update()
        selected = body.get("sel.first", "sel.last")
        for _kind, text in lines:
            assert text in selected
        assert body.bbox("end-1c") is not None                         # the last line is not cut off
    finally:
        root.destroy()


def test_the_web_page_takes_dropped_files_too():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'addEventListener("drop"' in js and "uploadFiles(Array.from(files))" in js
