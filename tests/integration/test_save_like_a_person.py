"""小言 opens its OWN Notepad, types, and saves through Notepad's Save As dialog.

The live run that prompted this reused the user's open 新文字文件 (6).txt, typed into
it and saved it with Ctrl+S. So this test checks, before typing anything, that the
foreground window is the fresh untitled one it opened, and stops otherwise. Only the
Notepad processes this test started are ended afterwards.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from app.agent import executor
from app.db import database
from app.desktop import service as desktop_service
from app.desktop.drivers import windows_uia
from app.tools import manifest

pytestmark = pytest.mark.skipif(not desktop_service.capability_ok(), reason="needs the Windows desktop")


def _notepad_pids() -> set[int]:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq notepad.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return {int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"notepad')}


def test_notepad_types_and_saves_through_its_own_dialog(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    database.init_db()
    database.add_workspace("test-save-as", str(out), "output")
    before = _notepad_pids()
    target = out / "記事本存檔測試.txt"
    try:
        opened = executor.run_tool("desktop_open_app", {"app_name": "記事本"}, confirmed=False)
        assert opened.success, opened.error_type
        window = opened.data["window"]
        title = str(window.get("title") or "")
        assert any(w in title for w in ("未命名", "無標題", "Untitled")), \
            f"opened {title!r}: a document of the user's, not a fresh window - stopping"
        handle = window["window_handle"]
        executor.run_tool("desktop_focus_window", {"window_handle": handle}, confirmed=False)
        time.sleep(0.5)
        fg = executor.run_tool("desktop_get_active_window", {}, confirmed=False).data or {}
        assert fg.get("window_handle") == handle, "the fresh Notepad is not in front - not typing"

        typed = executor.run_tool("desktop_type_text", {"text": "另存新檔測試 OK"}, confirmed=False)
        assert typed.success, typed.error_type
        saved = executor.run_tool("desktop_save_as", {"path": str(target), "window_handle": handle},
                                  confirmed=False, allowed_roots=[str(out)])
        assert saved.success and saved.verified, (saved.error_type, saved.data)
        assert "另存新檔測試 OK" in target.read_text(encoding="utf-8", errors="replace")

        again = executor.run_tool("desktop_save_as", {"path": str(target), "window_handle": handle},
                                  confirmed=False, allowed_roots=[str(out)])
        assert not again.success and again.error_type == "file_exists", "it must never overwrite"
    finally:
        for pid in _notepad_pids() - before:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        time.sleep(0.5)
        assert not (_notepad_pids() - before), "a Notepad this test opened was left running"

    manifest.record([{"tool_name": "desktop_save_as",
                      "test_name": "test_notepad_types_and_saves_through_its_own_dialog",
                      "passed": True}])
