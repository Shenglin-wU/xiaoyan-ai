from __future__ import annotations

import json
import sqlite3


def _database(path, *, memory_value="桃園市楊梅區"):
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
        conn.execute("CREATE TABLE user_memories (id INTEGER PRIMARY KEY, kind TEXT, key TEXT, value TEXT)")
        conn.execute("INSERT INTO settings VALUES ('assistant_nickname', '\"Friday\"', 'now')")
        conn.execute("INSERT INTO user_memories VALUES (1, 'profile', 'home_region', ?)",
                     (memory_value,))
        conn.commit()


def test_upgrade_guard_verifies_auth_preferences_and_database(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import upgrade_guard

    auth = tmp_path / "auth.json"
    orb = tmp_path / "orb.json"
    database = tmp_path / "xiaoyan.db"
    auth.write_text(json.dumps({"token": "private", "email": "a@example.com",
                                "device_id": "win-1"}), encoding="utf-8")
    orb.write_text(json.dumps({"name": "Friday", "voice": True}), encoding="utf-8")
    _database(database)
    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(upgrade_guard, "_targets", lambda: [
        {"name": "desktop_auth", "path": auth, "keys": ("token", "email", "device_id")},
        {"name": "orb_preferences", "path": orb, "keys": ("name", "voice")},
        {"name": "memory_database", "path": database, "kind": "sqlite"},
    ])

    captured = upgrade_guard.capture_before_update(current_version="0.0.58", target_version="0.0.59")
    verified = upgrade_guard.verify_after_update()

    assert captured["ok"] is True
    assert verified["ok"] is True
    snapshot = (tmp_path / "upgrade-preservation.json").read_text(encoding="utf-8")
    assert "private" not in snapshot
    assert "a@example.com" not in snapshot
    assert "桃園市楊梅區" not in snapshot


def test_upgrade_guard_detects_lost_or_changed_state(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import upgrade_guard

    state = tmp_path / "orb.json"
    state.write_text(json.dumps({"name": "Friday", "voice": True}), encoding="utf-8")
    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(upgrade_guard, "_targets", lambda: [
        {"name": "orb_preferences", "path": state, "keys": ("name", "voice")},
    ])
    upgrade_guard.capture_before_update(current_version="0.0.58", target_version="0.0.59")
    state.write_text(json.dumps({"name": "小言", "voice": False}), encoding="utf-8")

    verified = upgrade_guard.verify_after_update()

    assert verified["ok"] is False
    assert verified["checks"][0]["ok"] is False


def test_upgrade_guard_detects_database_content_loss(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import upgrade_guard

    database = tmp_path / "xiaoyan.db"
    _database(database)
    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(upgrade_guard, "_targets", lambda: [
        {"name": "memory_database", "path": database, "kind": "sqlite"},
    ])
    assert upgrade_guard.capture_before_update(
        current_version="0.0.58", target_version="0.0.59")["ok"] is True
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM user_memories")
        conn.commit()

    verified = upgrade_guard.verify_after_update()

    assert verified["ok"] is False
    assert verified["checks"][0]["reason"] == "state_changed"


def test_upgrade_guard_allows_additive_schema_migration(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import upgrade_guard

    database = tmp_path / "xiaoyan.db"
    _database(database)
    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(upgrade_guard, "_targets", lambda: [
        {"name": "memory_database", "path": database, "kind": "sqlite"},
    ])
    upgrade_guard.capture_before_update(current_version="0.0.58", target_version="0.0.59")
    with sqlite3.connect(database) as conn:
        conn.execute("ALTER TABLE user_memories ADD COLUMN confidence REAL DEFAULT 0.6")
        conn.commit()

    assert upgrade_guard.verify_after_update()["ok"] is True


def test_startup_verification_is_frozen_before_normal_state_changes(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import upgrade_guard

    database = tmp_path / "xiaoyan.db"
    _database(database)
    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(upgrade_guard, "_targets", lambda: [
        {"name": "memory_database", "path": database, "kind": "sqlite"},
    ])
    upgrade_guard.capture_before_update(current_version="0.0.58", target_version="0.0.59")
    first = upgrade_guard.verify_on_startup()
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO user_memories VALUES (2, 'preference', 'music', '熱血音樂')")
        conn.commit()

    later = upgrade_guard.verify_after_update()

    assert first["ok"] is True
    assert later["ok"] is True
    assert later["snapshot_id"] == first["snapshot_id"]
    assert later.get("verified_at")
