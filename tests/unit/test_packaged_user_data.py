"""Where an installed 小言 keeps its data (app/bootstrap/user_data.py, the launcher's first
step - formerly scripts/initialize_user_data.ps1)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.bootstrap import user_data

ROOT = Path(__file__).resolve().parents[2]


def test_packaged_launcher_migrates_identity_and_keeps_newer_state(tmp_path: Path) -> None:
    app_root = tmp_path / "安裝目錄" / "XiaoyanAI"
    legacy = app_root / "runtime"
    local_app_data = tmp_path / "使用者資料"
    durable = local_app_data / "XiaoyanAI" / "data"

    (legacy / "db").mkdir(parents=True)
    with sqlite3.connect(legacy / "db" / "xiaoyan.db") as connection:
        connection.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.executemany("INSERT INTO settings (key, value) VALUES (?, ?)",
                               [("assistant_nickname", json.dumps("Friday")), ("user_title", json.dumps("BOSS"))])
    (legacy / "orb_state.json").write_text(json.dumps({"name": "Friday"}), encoding="utf-8")
    (legacy / "skills" / "custom").mkdir(parents=True)
    (legacy / "skills" / "custom" / "skill.json").write_text("legacy-skill", encoding="utf-8")
    durable.mkdir(parents=True)                      # newer data wins over the old install's
    (durable / "orb_state.json").write_text(json.dumps({"name": "Nova"}), encoding="utf-8")

    env = {"LOCALAPPDATA": str(local_app_data)}
    assert user_data.configure(app_root, packaged=False, environ=env) == durable
    assert Path(env["XIAOYAN_DATA_ROOT"]) == durable
    assert Path(env["XIAOYAN_ORB_STATE_DIR"]) == local_app_data / "XiaoyanAI" / "state"
    with sqlite3.connect(durable / "db" / "xiaoyan.db") as connection:
        settings = dict(connection.execute("SELECT key, value FROM settings"))
    assert json.loads(settings["assistant_nickname"]) == "Friday"
    assert json.loads((durable / "orb_state.json").read_text(encoding="utf-8"))["name"] == "Nova"
    assert (durable / "skills" / "custom" / "skill.json").read_text() == "legacy-skill"
    assert (durable / user_data.MIGRATION_MARKER).is_file()

    # Once moved, never again: a later old file is not copied over.
    (legacy / "skills" / "later.json").write_text("x", encoding="utf-8")
    user_data.configure(app_root, packaged=False, environ=dict(env))
    assert not (durable / "skills" / "later.json").exists()


def test_a_development_run_keeps_an_explicit_data_folder(tmp_path: Path) -> None:
    explicit = tmp_path / "portable-data"
    env = {"XIAOYAN_DATA_ROOT": str(explicit), "LOCALAPPDATA": str(tmp_path / "lad")}
    assert user_data.configure(tmp_path / "app", packaged=False, environ=env) == explicit


def test_an_installed_copy_discards_inherited_test_settings(tmp_path: Path) -> None:
    contaminated = tmp_path / "repo" / "runtime" / "_pytest_tmp" / "xiaoyan_test_data_123"
    env = {"LOCALAPPDATA": str(tmp_path / "lad"), "XIAOYAN_DATA_ROOT": str(contaminated),
           "XIAOYAN_ORB_STATE_DIR": str(contaminated / "state"), "XIAOYAN_BROWSER_RUNTIME": "isolated",
           "XIAOYAN_BROWSER_MODE": "system"}
    user_data.configure(tmp_path / "installed-app", packaged=True, environ=env)
    assert Path(env["XIAOYAN_DATA_ROOT"]) == tmp_path / "lad" / "XiaoyanAI" / "data"
    assert Path(env["XIAOYAN_ORB_STATE_DIR"]) == tmp_path / "lad" / "XiaoyanAI" / "state"
    assert "XIAOYAN_BROWSER_RUNTIME" not in env and "XIAOYAN_BROWSER_MODE" not in env


def test_installed_launchers_mark_the_product_boundary() -> None:
    assert "--packaged" in (ROOT / "scripts" / "installer.iss").read_text(encoding="utf-8")
    assert "--packaged" in (ROOT / "啟動小言.bat").read_text(encoding="utf-8")
    boot = (ROOT / "app" / "bootstrap" / "launcher.py").read_text(encoding="utf-8")
    assert "project_root_hint" in boot and "data_root" in boot
    assert "def clear_other_service" in boot
