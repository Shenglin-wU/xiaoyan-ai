"""A folder not yet authorized is asked about, once, instead of refused.

Another computer (2026-11-02): 「幫我整理電腦桌面」 was answered 「我目前沒有存取電腦桌面
資料夾（C:\\Users\\otheruser\\OneDrive\\桌面）的權限…新增資料夾授權」. The everyday folders were
registered only by the web settings page, which was removed on 2026-10-22, so nothing on
that install was authorized and nothing could be. Owner: 「我要她完整控制電腦」."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import safety
from app.db import database
from app.files import known_folders


@pytest.fixture()
def place(tmp_path, monkeypatch):
    """A folder the test owns that the read wall would otherwise call AppData\\Temp."""
    root = tmp_path / "owner" / "照片整理"
    root.mkdir(parents=True)
    (root / "a.jpg").write_bytes(b"x")
    real_blocked = safety.is_read_blocked
    monkeypatch.setattr(safety, "is_read_blocked",
                        lambda p: False if str(tmp_path) in str(safety.canonicalize(p) or p)
                        else real_blocked(p))
    # The test's folder sits under the project's own runtime, which is never offered.
    monkeypatch.setattr(safety, "_own_folders", lambda: [])
    # (and on this machine it lies inside the real Desktop, where a NEW file may always go)
    monkeypatch.setattr(safety, "_new_file_place", lambda p: False)
    for w in database.list_workspaces():
        database.delete_workspace(w["id"])
    return root


def test_a_change_outside_the_workspaces_is_asked_with_the_folder_named(place, tmp_path):
    elsewhere = tmp_path / "其他"
    elsewhere.mkdir()
    v = safety.evaluate("file_create_directory", {"path": str(place / "旅遊")},
                        allowed_roots=[str(elsewhere)])
    assert v["allow"] and v["requires_confirmation"]
    assert v["authorize_folders"] == [str(safety.canonicalize(str(place)))]
    assert "照片整理" in v["summary"] and "不用再問" in v["summary"]


def test_system_home_and_own_folders_are_still_refused(place, tmp_path):
    other = [str(tmp_path / "其他")]
    assert not safety.evaluate("file_move", {"src": r"C:\Windows\win.ini", "dst": str(place / "w.ini")},
                               allowed_roots=other)["allow"]
    home = safety.evaluate("file_write", {"path": str(Path.home() / "x.txt")}, allowed_roots=other)
    assert not home["allow"] and home["reason"] == "outside_workspace"


def test_the_yes_authorizes_the_folder_and_the_work_goes_on(place, tmp_path):
    from app.agent import executor

    elsewhere = tmp_path / "其他"
    elsewhere.mkdir()
    args = {"path": str(place / "旅遊")}
    first = executor.run_tool("file_create_directory", args, allowed_roots=[str(elsewhere)])
    assert first.error_type == "needs_confirmation" or first.data.get("needs_confirmation") or not first.executed
    assert not (place / "旅遊").exists()
    done = executor.run_tool("file_create_directory", args, confirmed=True, allowed_roots=[str(elsewhere)])
    assert done.success, done.error_message
    assert (place / "旅遊").is_dir()
    assert str(safety.canonicalize(str(place))) in [str(safety.canonicalize(p)) for p in database.workspace_roots(None)]
    # Later calls in the same turn (the loop still holds the old roots) are not asked again.
    again = safety.evaluate("file_create_directory", {"path": str(place / "美食")},
                            allowed_roots=[str(elsewhere)])
    assert again["allow"] and not again.get("authorize_folders")


def test_everyday_folders_are_registered_unless_removed(tmp_path, monkeypatch):
    desk = tmp_path / "OneDrive" / "桌面"
    docs = tmp_path / "Documents"
    desk.mkdir(parents=True)
    docs.mkdir()
    monkeypatch.setattr(known_folders, "_CACHE", {})
    monkeypatch.setattr(known_folders, "_ask_windows",
                        lambda name: {"Desktop": desk, "Documents": docs}.get(name))
    added = []
    monkeypatch.setattr(database, "list_workspaces", lambda: [])
    monkeypatch.setattr(database, "add_workspace", lambda name, path, level: added.append((name, path, level)) or 1)
    monkeypatch.setattr(known_folders, "declined", lambda: {known_folders._norm(docs)})
    known_folders.ensure_everyday_folders()
    assert ("桌面", str(desk), "organize") in added
    assert not any(p == str(docs) for _n, p, _l in added)          # the owner removed it


def test_removing_a_workspace_is_remembered(tmp_path):
    from app.api import settings

    folder = tmp_path / "下載"
    folder.mkdir()
    ws = database.add_workspace("下載", str(folder), "organize")
    assert settings.del_ws(ws)["ok"]
    assert known_folders._norm(folder) in known_folders.declined()


def test_a_bulk_move_out_of_the_workspaces_is_asked_too(place, tmp_path):
    """file_move_many's pairs were checked only for protected places, so the question
    never came and the tool itself refused every file (0.1.81, stability check)."""
    elsewhere = tmp_path / "其他"
    elsewhere.mkdir()
    moves = [{"src": str(place / "a.jpg"), "dst": str(place / "照片" / "a.jpg")}]
    v = safety.evaluate("file_move_many", {"moves": moves}, allowed_roots=[str(elsewhere)])
    assert v["allow"] and v["requires_confirmation"]
    assert v["authorize_folders"] == [str(safety.canonicalize(str(place)))]
    inside = safety.evaluate("file_move_many", {"moves": moves}, allowed_roots=[str(place)])
    assert inside["allow"] and not inside["requires_confirmation"]
    walled = safety.evaluate("file_move_many", {"moves": [{"src": str(place / "a.jpg"),
                                                           "dst": r"C:\Windows\a.jpg"}]},
                             allowed_roots=[str(place)])
    assert not walled["allow"]
