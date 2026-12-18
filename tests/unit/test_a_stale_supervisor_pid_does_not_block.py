"""A stale supervisor.pid must not block startup forever.

On POSIX, ProcessLookupError (no such process) was read as 「alive」, so a pid file
left by a crash blocked every later start on a Mac. On Windows a PID is reused after
a reboot, so a stale file can name an unrelated live process; the supervisor is
always a Python interpreter, so only a python/pythonw image counts.
"""
from __future__ import annotations

import os
import sys

import pytest

from app.runtime import service_manager


def _posix(monkeypatch, kill_error):
    monkeypatch.setattr(service_manager.sys, "platform", "darwin")

    def fake_kill(pid, sig):
        if kill_error is not None:
            raise kill_error

    monkeypatch.setattr(service_manager.os, "kill", fake_kill)


def test_posix_no_such_process_is_not_alive(monkeypatch):
    _posix(monkeypatch, ProcessLookupError())
    assert service_manager._pid_alive(424242) is False


def test_posix_permission_error_means_it_exists(monkeypatch):
    _posix(monkeypatch, PermissionError())
    assert service_manager._pid_alive(424242) is True


def test_posix_stale_pid_file_is_taken_over(monkeypatch, tmp_path):
    monkeypatch.setattr(service_manager, "PID_FILE", tmp_path / "supervisor.pid")
    monkeypatch.setattr(service_manager, "_SERVICE_DIR", tmp_path)
    (tmp_path / "supervisor.pid").write_text("424242", encoding="utf-8")
    _posix(monkeypatch, ProcessLookupError())
    res = service_manager.acquire_lock(pid=111)
    assert res == {"acquired": True, "holder_pid": 111}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process image check")
def test_windows_a_reused_pid_of_another_program_is_not_the_supervisor(monkeypatch):
    monkeypatch.setattr(service_manager, "_win_process_image",
                        lambda handle: "C:\\Windows\\explorer.exe")
    assert service_manager._pid_alive(os.getpid()) is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process image check")
def test_windows_a_live_python_supervisor_is_alive():
    # This test process is a real, live python.exe.
    assert service_manager._pid_alive(os.getpid()) is True


def test_python_images_are_recognised():
    assert service_manager._is_python_image("C:\\Python311\\pythonw.exe")
    assert service_manager._is_python_image("/usr/local/bin/python3.11")
    assert not service_manager._is_python_image("C:\\Windows\\System32\\svchost.exe")
