"""Opening a folder is confirmed by a NEW window with its name, even behind others -
and never by a same-titled window the user already had open.
"""

from __future__ import annotations

import os

from app.desktop import worker


def _run(tmp_path, monkeypatch, windows_after):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    users_window = {"window_handle": 111, "title": "Downloads", "process_name": "explorer.exe"}
    lists = iter([[users_window], [users_window, *windows_after]])
    monkeypatch.setattr(worker.win, "list_windows", lambda: next(lists, [users_window, *windows_after]))
    monkeypatch.setattr(worker.win, "get_foreground",
                        lambda: {"window_handle": 5, "title": "小言", "process_name": "python.exe"})
    monkeypatch.setattr(os, "startfile", lambda _p: None, raising=False)
    monkeypatch.setattr(worker.time, "sleep", lambda _s: None)
    return worker._open_path({"path": str(folder)})


def test_a_new_window_behind_the_front_one_confirms_the_open(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, [{"window_handle": 222, "title": "Downloads"}])
    assert r["success"] and r["verified"] and r["window"]["window_handle"] == 222


def test_the_users_own_same_titled_window_does_not_confirm_it(tmp_path, monkeypatch):
    clock = iter(range(0, 1000))
    monkeypatch.setattr(worker.time, "monotonic", lambda: next(clock))
    r = _run(tmp_path, monkeypatch, [])
    assert r["success"] and not r["verified"]
