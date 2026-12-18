"""Assignments, their prepared items and their history, kept on this computer.

Everything is a JSON file under DATA_ROOT/assignments, written atomically, so an
assignment survives a restart, an update and a crash in the middle of a write. Nothing
secret is kept here: account names, schedules, the owner's rules and the drafts.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.files import atomic

ACTIVE, PAUSED, STOPPED = "active", "paused", "stopped"
HISTORY_KEEP = 1000
DRAFTS_KEEP = 400

_LOCK = threading.RLock()


def _dir() -> Path:
    return Path(paths.DATA_ROOT) / "assignments"


def _read(name: str, default: Any) -> Any:
    try:
        return json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(name: str, value: Any) -> None:
    atomic.write_text(_dir() / name, json.dumps(value, ensure_ascii=False, indent=1))


# ── assignments ──────────────────────────────────────────────────────────────────
def all_assignments() -> list[dict[str, Any]]:
    with _LOCK:
        data = _read("assignments.json", {"next_id": 1, "items": []})
        return [dict(a) for a in data.get("items") or []]


def get(assignment_id: int) -> Optional[dict[str, Any]]:
    return next((a for a in all_assignments() if int(a.get("id") or 0) == int(assignment_id)), None)


def add(assignment: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        data = _read("assignments.json", {"next_id": 1, "items": []})
        item = {**assignment, "id": int(data.get("next_id") or 1),
                "created_at": time.time(), "updated_at": time.time()}
        data["next_id"] = item["id"] + 1
        data.setdefault("items", []).append(item)
        _write("assignments.json", data)
        return dict(item)


def update(assignment_id: int, **changes: Any) -> Optional[dict[str, Any]]:
    with _LOCK:
        data = _read("assignments.json", {"next_id": 1, "items": []})
        for item in data.get("items") or []:
            if int(item.get("id") or 0) == int(assignment_id):
                for key, value in changes.items():
                    if isinstance(value, dict) and isinstance(item.get(key), dict):
                        item[key] = {**item[key], **value}
                    else:
                        item[key] = value
                item["updated_at"] = time.time()
                _write("assignments.json", data)
                return dict(item)
    return None


# ── prepared items (drafts) ──────────────────────────────────────────────────────
def drafts(assignment_id: Optional[int] = None) -> list[dict[str, Any]]:
    with _LOCK:
        rows = _read("drafts.json", [])
    return [d for d in rows if assignment_id is None or int(d.get("assignment_id") or 0) == int(assignment_id)]


def draft_for(assignment_id: int, slot: str) -> Optional[dict[str, Any]]:
    """The draft for that time - the newest one when the owner asked for a rewrite."""
    found = [d for d in drafts(assignment_id) if d.get("slot") == slot]
    live = [d for d in found if not d.get("replaced")]
    return (live or found or [None])[-1]


def get_draft(draft_id: str) -> Optional[dict[str, Any]]:
    return next((d for d in drafts() if d.get("id") == draft_id), None)


def save_draft(draft: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        rows = [d for d in _read("drafts.json", []) if d.get("id") != draft.get("id")]
        draft = {**draft, "updated_at": time.time()}
        rows.append(draft)
        _write("drafts.json", rows[-DRAFTS_KEEP:])
        return dict(draft)


def update_draft(draft_id: str, **changes: Any) -> Optional[dict[str, Any]]:
    with _LOCK:
        draft = get_draft(draft_id)
        if draft is None:
            return None
        return save_draft({**draft, **changes})


# ── groups: one instruction, several destinations ────────────────────────────────
# A group is what the owner asked for in one sentence (「幫我經營 FB 粉專、IG 和脆…」).
# Each destination in it is a whole assignment of its own (identity, permissions, schedule,
# drafts, style, media, history, run records), so nothing - least of all an approval - is
# shared between destinations; the group only holds them together for the owner.
def groups() -> list[dict[str, Any]]:
    with _LOCK:
        data = _read("groups.json", {"next_id": 1, "items": []})
        return [dict(g) for g in data.get("items") or []]


def get_group(group_id: int) -> Optional[dict[str, Any]]:
    return next((g for g in groups() if int(g.get("id") or 0) == int(group_id)), None)


def add_group(group: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        data = _read("groups.json", {"next_id": 1, "items": []})
        item = {**group, "id": int(data.get("next_id") or 1), "created_at": time.time(), "updated_at": time.time()}
        data["next_id"] = item["id"] + 1
        data.setdefault("items", []).append(item)
        _write("groups.json", data)
        return dict(item)


def update_group(group_id: int, **changes: Any) -> Optional[dict[str, Any]]:
    with _LOCK:
        data = _read("groups.json", {"next_id": 1, "items": []})
        for item in data.get("items") or []:
            if int(item.get("id") or 0) == int(group_id):
                item.update(changes)
                item["updated_at"] = time.time()
                _write("groups.json", data)
                return dict(item)
    return None


# ── history ──────────────────────────────────────────────────────────────────────
def note(assignment_id: int, kind: str, message: str, **extra: Any) -> None:
    with _LOCK:
        rows = _read("history.json", [])
        rows.append({"at": time.time(), "assignment_id": int(assignment_id), "kind": kind,
                     "message": message[:300], **extra})
        _write("history.json", rows[-HISTORY_KEEP:])


def history(assignment_id: Optional[int] = None, limit: int = 100) -> list[dict[str, Any]]:
    with _LOCK:
        rows = _read("history.json", [])
    rows = [r for r in rows if assignment_id is None or int(r.get("assignment_id") or 0) == int(assignment_id)]
    return rows[-limit:][::-1]


def forget_all() -> None:
    """For tests."""
    with _LOCK:
        for name in ("assignments.json", "drafts.json", "history.json", "groups.json", "live_operation.json"):
            try:
                (_dir() / name).unlink()
            except Exception:  # noqa: BLE001
                pass
