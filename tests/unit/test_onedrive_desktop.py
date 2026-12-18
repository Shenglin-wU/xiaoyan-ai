"""The Desktop Windows really uses, not the one it usually is.

Another computer (2026-11-02): its Desktop is 「OneDrive\\桌面」, and 小言 had registered
「C:\\Users\\<name>\\Desktop」 for organizing - so 「幫我整理桌面」 could move nothing."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.files import known_folders


@pytest.fixture()
def onedrive_desktop(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)            # the old, empty one
    real = tmp_path / "home" / "OneDrive" / "桌面"
    real.mkdir(parents=True)
    (real / "報價單.xlsx").write_text("x", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(known_folders, "_CACHE", {})
    monkeypatch.setattr(known_folders, "_ask_windows",
                        lambda name: real if name == "Desktop" else None)
    return home, real


def test_the_real_desktop_comes_first(onedrive_desktop):
    home, real = onedrive_desktop
    assert known_folders.real("Desktop") == real
    assert known_folders.all_places("Desktop") == [real, home / "Desktop"]
    assert known_folders.name_of(real) == "Desktop"


def test_an_old_install_gets_the_real_desktop_registered(onedrive_desktop, monkeypatch):
    home, real = onedrive_desktop
    from app.db import database

    added = []
    monkeypatch.setattr(database, "list_workspaces", lambda: [
        {"id": 1, "display_name": "桌面", "path": str(home / "Desktop"), "permission_level": "organize"}])
    monkeypatch.setattr(database, "add_workspace",
                        lambda name, path, level: added.append((name, path, level)) or 2)
    assert known_folders.ensure_everyday_folders() == 1
    assert added == [("桌面", str(real), "organize")]


def test_setup_registers_where_windows_keeps_the_desktop(onedrive_desktop, monkeypatch):
    home, real = onedrive_desktop
    from app.api import settings
    from app.db import database

    added = []
    monkeypatch.setattr(database, "list_workspaces", lambda: [])
    monkeypatch.setattr(database, "add_workspace",
                        lambda name, path, level: added.append((name, path)) or 1)
    settings.setup_common()
    assert ("桌面", str(real)) in added


def test_the_desktop_word_points_at_the_real_desktop(onedrive_desktop):
    _home, real = onedrive_desktop
    from app.files import browse, workspace_policy

    assert Path(browse.resolve_location("幫我看桌面有什麼")) == real
    assert real in [Path(p) for p in workspace_policy.standard_user_folders()]
