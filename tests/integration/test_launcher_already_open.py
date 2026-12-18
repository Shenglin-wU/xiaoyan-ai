"""Opening 小言 again (owner, 2026-11-11 and 2026-11-20).

`already_open` is run against stand-in servers on other ports (the installed 小言 on
8800 / 8806 is never touched), and the real launcher is started twice in quick
succession in its demo mode (the real lock and window, no setup) to count windows.
"""
from __future__ import annotations

import ctypes
import hashlib
import http.server
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.bootstrap import launcher

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the launcher's window is Windows")


@pytest.fixture()
def stand_ins(tmp_path, monkeypatch):
    prog, data = tmp_path / "prog", tmp_path / "data"
    prog.mkdir()
    data.mkdir()
    (prog / "requirements-runtime.txt").write_text("fastapi\n")
    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(data))
    state = {"root": str(prog), "data": str(data), "version": "0.1.91", "shown": [], "slow": False}

    class Status(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if state["slow"]:
                time.sleep(5)
            body = json.dumps({"project_root_hint": state["root"], "paths": {"data_root": state["data"]},
                               "release_version": state["version"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    service = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Status)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    ball = socket.socket()
    ball.bind(("127.0.0.1", 0))
    ball.listen(4)
    ball.settimeout(0.3)
    stop = threading.Event()

    def ball_loop():
        while not stop.is_set():
            try:
                conn, _ = ball.accept()
            except OSError:
                continue
            conn.settimeout(2)
            try:
                state["shown"].append(conn.recv(16))
            except OSError:
                pass
            conn.close()

    threading.Thread(target=ball_loop, daemon=True).start()
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    closed = free.getsockname()[1]
    free.close()

    def run(*, port=None, orb=None) -> bool:
        state["shown"].clear()
        monkeypatch.setattr(launcher, "SERVICE_PORT", port or service.server_address[1])
        monkeypatch.setattr(launcher, "ORB_PORT", orb or ball.getsockname()[1])
        result = launcher.already_open(launcher.Install(prog, packaged=False))
        time.sleep(0.2)
        return result

    stamp = data / ".req.stamp"
    md5 = hashlib.md5((prog / "requirements-runtime.txt").read_bytes()).hexdigest().upper()
    try:
        yield {"run": run, "state": state, "stamp": stamp, "md5": md5, "prog": prog, "closed": closed}
    finally:
        stop.set()
        service.shutdown()
        ball.close()


def test_with_the_ball_and_the_service_up_it_only_calls_the_ball_forward(stand_ins):
    s = stand_ins
    s["stamp"].write_text(s["md5"] + "\n")
    assert s["run"]() is True
    assert s["state"]["shown"] == [b"show\n"]


def test_anything_still_to_prepare_goes_through_the_preparation(stand_ins):
    s = stand_ins
    assert s["run"]() is False                                   # first run: nothing installed yet
    s["stamp"].write_text("OLDHASH\n")
    assert s["run"]() is False                                   # an update's packages are waiting
    s["stamp"].write_text(s["md5"] + "\n")
    s["state"]["root"] = str(s["prog"].parent / "another")
    assert s["run"]() is False                                   # the port answers for another install
    s["state"]["root"] = str(s["prog"])
    (s["prog"] / "build_info.json").write_text(json.dumps({"release_version": "0.1.92"}))
    assert s["run"]() is False                                   # newer files under an older service
    s["state"]["version"] = "0.1.92"
    assert s["run"]() is True


def test_a_busy_service_under_a_running_ball_is_not_a_reason_to_prepare(stand_ins):
    """On a slow computer /api/status may take seconds; the ball is up and the service
    listens - a second 「正在準備」 window there was the bug, not a fix."""
    s = stand_ins
    s["stamp"].write_text(s["md5"] + "\n")
    s["state"]["slow"] = True
    assert s["run"]() is True


def test_with_no_ball_it_prepares_and_does_not_wait_long(stand_ins):
    s = stand_ins
    s["stamp"].write_text(s["md5"] + "\n")
    t0 = time.time()
    assert s["run"](orb=s["closed"]) is False
    assert s["run"](port=s["closed"], orb=s["closed"]) is False
    assert s["state"]["shown"] == []
    assert time.time() - t0 < 3


# --------------------------------------------------------------------- real launches --
def _windows() -> int:
    user32 = ctypes.windll.user32
    found = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(h, _):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(ctypes.c_void_p(h), buf, 64)
        if buf.value == "XiaoyanLauncherWindow" and user32.IsWindowVisible(ctypes.c_void_p(h)):
            found.append(h)
        return True

    user32.EnumWindows(proc(cb), 0)
    return len(found)


def _pythonw() -> str:
    base = Path(getattr(sys, "_base_executable", "") or sys.executable).with_name("pythonw.exe")
    return str(base if base.is_file() else Path(sys.executable).with_name("pythonw.exe"))


def _launch(*args: str) -> subprocess.Popen:
    return subprocess.Popen([_pythonw(), "-E", "-s", str(ROOT / "XiaoyanLauncher.pyw"), *args])


def test_two_quick_clicks_show_one_window():
    lock = f"Local\\XiaoyanAI.Launcher.test.{time.time_ns()}"
    first = _launch("--demo", "3", "--demo-lock", lock)
    time.sleep(0.15)
    second = _launch("--demo", "3", "--demo-lock", lock)
    most, t0 = 0, time.time()
    while first.poll() is None and time.time() - t0 < 25:
        most = max(most, _windows())
        time.sleep(0.05)
    second.wait(10)
    assert most == 1
    assert second.returncode == 0


def test_the_window_can_be_covered_by_whatever_the_owner_uses():
    """Owner, 2026-11-20: 「使用者要用電腦就可以擋住這個 不要讓他一直在最上層」."""
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    lock = f"Local\\XiaoyanAI.Launcher.test.{time.time_ns()}"
    before = user32.GetForegroundWindow()
    proc = _launch("--demo", "3", "--demo-lock", lock)
    try:
        hwnd, t0 = None, time.time()
        while not hwnd and time.time() - t0 < 10:
            hwnd = user32.FindWindowW("XiaoyanLauncherWindow", None)
            time.sleep(0.05)
        assert hwnd
        time.sleep(0.5)
        style = user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20)        # GWL_EXSTYLE
        assert not style & 0x8                                          # WS_EX_TOPMOST
        assert user32.GetForegroundWindow() == before                   # the keyboard stays where it was
    finally:
        proc.wait(20)


def test_a_click_while_the_ball_is_coming_up_shows_no_second_window():
    lock = f"Local\\XiaoyanAI.Launcher.test.{time.time_ns()}"
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    port = str(srv.getsockname()[1])
    first = _launch("--demo", "1.5", "--demo-ball-port", port, "--demo-lock", lock)
    time.sleep(2.2)                                   # its steps are done; it waits for the ball
    second = _launch("--demo", "1.5", "--demo-ball-port", port, "--demo-lock", lock)
    threading.Timer(2.5, lambda: srv.listen(4)).start()
    most, t0 = 0, time.time()
    while (first.poll() is None or second.poll() is None) and time.time() - t0 < 30:
        most = max(most, _windows())
        time.sleep(0.05)
    srv.close()
    assert most == 1
    assert first.returncode == 0 and second.returncode == 0
