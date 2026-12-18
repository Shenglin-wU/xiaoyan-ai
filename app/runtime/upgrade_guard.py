"""Capture and verify user-state continuity across installer updates.

Only hashes, schema names, and row counts are persisted. Raw settings, auth
tokens, messages, and memories never enter the update snapshot.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from app import paths


_PROTECTED_TABLES = (
    "settings", "conversations", "messages", "workspaces",
    "pending_confirmations", "conversation_state", "task_state",
    "user_memories", "routines", "product_users", "subscriptions",
    "skill_market_listings", "device_pairings",
)


def _snapshot_path() -> Path:
    return paths.DATA_ROOT / "upgrade-preservation.json"


def _result_path() -> Path:
    return paths.DATA_ROOT / "upgrade-preservation-result.json"


def _digest(value: Any) -> str:
    body = json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def _selected_json_state(path: Path, keys: tuple[str, ...]) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"ok": False, "reason": "json_not_object"}
        selected = {key: data.get(key) for key in keys if key in data}
        return {"ok": True, "fingerprint": _digest(selected),
                "selected_key_count": len(selected)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"json_unreadable:{type(exc).__name__}"}


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _sqlite_table_state(conn: sqlite3.Connection, table: str,
                        columns: list[str] | None = None) -> dict[str, Any]:
    quoted = _quote_identifier(table)
    current_columns = [str(row[1]) for row in conn.execute(f"PRAGMA table_info({quoted})")]
    selected_columns = current_columns if columns is None else list(columns)
    if any(name not in current_columns for name in selected_columns):
        missing = sorted(set(selected_columns) - set(current_columns))
        return {"ok": False, "reason": "columns_missing", "missing_columns": missing}
    projection = ",".join(_quote_identifier(name) for name in selected_columns) or "rowid"
    row_hashes = []
    for row in conn.execute(f"SELECT {projection} FROM {quoted}"):
        normalized = [value.hex() if isinstance(value, bytes) else value for value in row]
        row_hashes.append(_digest(normalized))
    row_hashes.sort()
    return {
        "ok": True,
        "columns": selected_columns,
        "row_count": len(row_hashes),
        "content_fingerprint": _digest(row_hashes),
    }


def _sqlite_state(path: Path, expected: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as conn:
            quick = str(conn.execute("PRAGMA quick_check").fetchone()[0])
            if quick.lower() != "ok":
                return {"ok": False, "reason": "sqlite_quick_check_failed"}
            actual_tables = {
                str(row[0]) for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            requested = ((expected or {}).get("tables") or {}).keys() if expected else _PROTECTED_TABLES
            tables: dict[str, Any] = {}
            for table in requested:
                if table not in actual_tables:
                    if expected and table in ((expected or {}).get("tables") or {}):
                        tables[table] = {"ok": False, "reason": "table_missing"}
                    continue
                old = ((expected or {}).get("tables") or {}).get(table) or {}
                tables[table] = _sqlite_table_state(conn, table, old.get("columns"))
            return {"ok": all(item.get("ok") for item in tables.values()),
                    "quick_check": "ok", "tables": tables}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"sqlite_unreadable:{type(exc).__name__}"}


def _targets() -> list[dict[str, Any]]:
    from app.orb import auth

    try:
        from app.orb import app as orb_app
        orb_state = Path(orb_app._STATE_FILE)
    except Exception:  # noqa: BLE001
        orb_state = paths.DATA_ROOT / "orb_state.json"
    return [
        {"name": "desktop_auth", "path": Path(auth._AUTH_FILE), "kind": "json",
         "keys": ("token", "email", "device_id")},
        {"name": "desktop_key_marker", "path": Path(auth._KEY_FILE), "kind": "json",
         "keys": ("saved",)},
        {"name": "desktop_config", "path": Path(auth._CONFIG_FILE), "kind": "json",
         "keys": ("site",)},
        {"name": "orb_preferences", "path": orb_state, "kind": "json",
         "keys": ("name", "voice", "voice_standby", "remote_control")},
        {"name": "memory_database", "path": paths.DATABASE_PATH, "kind": "sqlite"},
    ]


def _capture_target(target: dict[str, Any]) -> dict[str, Any]:
    path = Path(target["path"])
    state: dict[str, Any] = {
        "name": target["name"], "kind": target.get("kind", "json"),
        "exists": path.exists(), "size": path.stat().st_size if path.exists() else 0,
    }
    if not path.exists():
        return {**state, "capture_ok": True}
    detail = (_sqlite_state(path) if state["kind"] == "sqlite"
              else _selected_json_state(path, tuple(target.get("keys") or ())))
    return {**state, "capture_ok": bool(detail.get("ok")), "state": detail}


def capture_before_update(*, current_version: str, target_version: str) -> dict[str, Any]:
    states = [_capture_target(target) for target in _targets()]
    payload = {
        "snapshot_id": hashlib.sha256(
            f"{_dt.datetime.now().isoformat()}:{current_version}:{target_version}".encode()
        ).hexdigest()[:24],
        "captured_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "current_version": current_version,
        "target_version": target_version,
        "states": states,
        "privacy": "hashes_schema_and_counts_only_no_raw_user_values",
    }
    path = _snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _result_path().unlink(missing_ok=True)
    failures = [state["name"] for state in states if not state.get("capture_ok")]
    return {"ok": not failures, "path": str(path), "state_count": len(states),
            "failed_states": failures, "snapshot_id": payload["snapshot_id"]}


def _evaluate(before: dict[str, Any]) -> dict[str, Any]:
    current = {target["name"]: target for target in _targets()}
    checks = []
    for old in before.get("states") or []:
        if not old.get("exists"):
            continue
        target = current.get(old.get("name"))
        exists = bool(target and Path(target["path"]).exists())
        detail: dict[str, Any] = {}
        same = False
        if exists and target:
            if old.get("kind") == "sqlite":
                detail = _sqlite_state(Path(target["path"]), old.get("state") or {})
                old_tables = (old.get("state") or {}).get("tables") or {}
                new_tables = detail.get("tables") or {}
                same = bool(detail.get("ok")) and all(
                    (new_tables.get(name) or {}).get("row_count") == state.get("row_count")
                    and (new_tables.get(name) or {}).get("content_fingerprint")
                    == state.get("content_fingerprint")
                    for name, state in old_tables.items()
                )
            else:
                detail = _selected_json_state(Path(target["path"]), tuple(target.get("keys") or ()))
                same = bool(detail.get("ok")) and detail.get("fingerprint") == (
                    old.get("state") or {}).get("fingerprint")
        checks.append({"name": old.get("name"), "ok": same, "exists": exists,
                       "kind": old.get("kind", "json"),
                       "reason": "" if same else detail.get("reason", "state_changed")})
    return {
        "ok": all(check["ok"] for check in checks),
        "available": True,
        "snapshot_id": before.get("snapshot_id", ""),
        "from_version": before.get("current_version", ""),
        "target_version": before.get("target_version", ""),
        "checks": checks,
        "privacy": "no_raw_user_values_in_result",
    }


def verify_after_update(*, persist: bool = False) -> dict[str, Any]:
    snapshot = _snapshot_path()
    if not snapshot.exists():
        return {"ok": True, "available": False, "reason": "no_update_snapshot"}
    try:
        before = json.loads(snapshot.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "available": True,
                "reason": f"snapshot_unreadable:{type(exc).__name__}"}
    result_path = _result_path()
    if result_path.exists() and not persist:
        try:
            cached = json.loads(result_path.read_text(encoding="utf-8"))
            if cached.get("snapshot_id") == before.get("snapshot_id"):
                return cached
        except Exception:  # noqa: BLE001
            pass
    result = _evaluate(before)
    if persist:
        result["verified_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def verify_on_startup() -> dict[str, Any]:
    """Freeze update continuity evidence before normal runtime can mutate state.

    Only the FIRST start after an update can judge it: every later start compared the
    same old snapshot with a database the owner had since used, and recorded
    ok=False (40 of 60 starts on the installed copy) - a false alarm that problem
    reports and diagnostics then read. The first verdict for a snapshot is kept."""
    snapshot = _snapshot_path()
    result_path = _result_path()
    if snapshot.exists() and result_path.exists():
        try:
            before = json.loads(snapshot.read_text(encoding="utf-8"))
            cached = json.loads(result_path.read_text(encoding="utf-8"))
            if cached.get("snapshot_id") and cached.get("snapshot_id") == before.get("snapshot_id"):
                return cached
        except Exception:  # noqa: BLE001 - unreadable: judge again
            pass
    return verify_after_update(persist=True)
