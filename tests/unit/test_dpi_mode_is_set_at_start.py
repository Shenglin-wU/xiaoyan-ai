"""The server process is per-monitor DPI aware from its start (2026-12-08).

Measured before the fix: a process started like the server was DPI-unaware (0) at start, after
importing app.main and after making the UI Automation client, and per-monitor (2) only once the
first real click ran input_controller._ensure_dpi_aware. Microsoft: the mode is set before any
call that depends on it, and UI Automation answers in physical pixels whatever the client's
mode - so an unaware client mixes two coordinate spaces on a display scaled above 100 %.

The real calls run in processes of their own (no window, no input); the test process keeps
its mode (conftest)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows DPI awareness")

_CHILD = r"""
import json, sys, threading
sys.path.insert(0, {root!r})
from app.desktop import dpi_scaling
out = {{"at_start": dpi_scaling.awareness()}}
{body}
print("RESULT " + json.dumps(out))
"""


def _run(body: str) -> dict:
    code = _CHILD.format(root=str(ROOT), body=body)
    p = subprocess.run([sys._base_executable or sys.executable, "-X", "utf8", "-c", code], capture_output=True,
                       text=True, encoding="utf-8", timeout=60, cwd=str(ROOT))
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), "")
    assert line, p.stderr[-800:]
    return json.loads(line[7:])


def test_python_itself_starts_unaware():
    """python.exe carries no DPI entry in its manifest: nothing is aware unless it says so."""
    assert _run("pass")["at_start"] == 0


def test_the_start_makes_the_whole_process_per_monitor_aware():
    out = _run("""
out["prepared"] = dpi_scaling.prepare_process()
out["after"] = dpi_scaling.awareness()
seen = {}
t = threading.Thread(target=lambda: seen.setdefault("thread", dpi_scaling.awareness()))
t.start(); t.join()
import ctypes
u = ctypes.windll.user32
u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
box = {}
def in_thread():
    box["ctx"] = int(u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext()))
t = threading.Thread(target=in_thread); t.start(); t.join()
out["new_thread_context"] = box["ctx"]
out["again"] = dpi_scaling.prepare_process()
""")
    assert out["at_start"] == 0
    assert out["prepared"] == {"before": 0, "after": 2, "ok": True}
    assert out["after"] == 2
    assert out["new_thread_context"] == 2          # a thread started later runs in the same mode
    assert out["again"] == {"before": 2, "after": 2, "ok": True}     # asking twice changes nothing


def test_the_click_path_finds_it_already_set():
    """What the lazy call does now: nothing left to change, and the mode stays per monitor."""
    out = _run("""
dpi_scaling.prepare_process()
from app.desktop import input_controller
input_controller._ensure_dpi_aware()
out["after_click_path"] = dpi_scaling.awareness()
""")
    assert out["after_click_path"] == 2


def test_the_server_start_calls_it_first():
    src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    start = src.index("async def lifespan(app: FastAPI):")
    body = src[start:src.index("yield", start)]
    assert "dpi_scaling.prepare_process()" in body
    # Before the banner, the database and every background job that could read the screen.
    assert body.index("dpi_scaling.prepare_process()") < body.index("paths.ensure_dirs()")
    assert body.index("dpi_scaling.prepare_process()") < body.index("init_db()")


def test_the_test_process_itself_is_left_alone():
    from app.desktop import dpi_scaling

    assert dpi_scaling.prepare_process().get("skipped") == "unit_test"
