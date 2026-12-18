"""「小言球自己消失」 (owner, 2026-11-21): the orb closed through its clean-exit path and
nothing said which one. Every exit now writes its reason, and errors nothing caught are
written to the orb's own log instead of vanishing under pythonw."""

from __future__ import annotations

import threading
import types
from pathlib import Path

import pytest

from app import paths
from app.orb import exit_log


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(exit_log, "_EXIT_NOTED", False)
    yield
    log = Path(paths.LOGS_PATH) / "orb.log"
    log.unlink(missing_ok=True)


def _log() -> str:
    return (Path(paths.LOGS_PATH) / "orb.log").read_text(encoding="utf-8")


def test_the_first_exit_reason_is_the_one_kept():
    exit_log.exited("ball_menu")
    exit_log.exited("main_loop_ended")
    text = _log()
    assert "exit reason=ball_menu" in text and "main_loop_ended" not in text


def test_an_error_in_a_thread_is_written_down_not_lost(monkeypatch):
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr("sys.excepthook", __import__("sys").excepthook)
    monkeypatch.setattr(exit_log.faulthandler, "enable", lambda **k: None)
    exit_log.start()

    def boom():
        raise RuntimeError("聲音裝置不見了")

    t = threading.Thread(target=boom, name="orb-voice")
    t.start()
    t.join()
    text = _log()
    assert "start" in text and "error in thread orb-voice" in text and "RuntimeError" in text


def test_quit_writes_its_reason_before_closing():
    from app.orb.app import Orb

    closed = []
    fake = types.SimpleNamespace(
        _save_state=lambda: None, _native_voice=None,
        _tray=types.SimpleNamespace(stop=lambda: None),
        _instance_ipc_stop=threading.Event(), _instance_ipc_sock=None,
        destroy=lambda: closed.append(True))
    Orb._quit(fake, "tray_menu")
    assert closed and "exit reason=tray_menu" in _log()


def test_every_way_to_close_the_ball_names_itself():
    src = (Path(__file__).resolve().parents[2] / "app" / "orb" / "app.py").read_text(encoding="utf-8")
    for reason in ("ball_menu", "tray_menu", "update", "window_closed", "main_loop_ended"):
        assert f'"{reason}"' in src, reason
    assert "command=self._quit)" not in src and "self.after(0, self._quit)" not in src
