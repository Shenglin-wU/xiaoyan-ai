"""Companion extension bridge (開發指令 §二/§五) — the app-side client the agent
uses to drive the user's NORMAL browser through the Companion extension (DOM /
accessibility / media) WITHOUT CDP, UIA web-content, or Vision.

This is the PRIMARY page-understanding channel for a normal browser; Vision is
only a fallback. It talks to the companion broker; honest `available()` when no
extension is connected.
"""

from __future__ import annotations

from typing import Any, Optional

from app.browser import browser_companion_server as server
from app.browser import extension_protocol as proto
from app.browser import page_accessibility_service as pas

_rev = {"n": 0}


def available() -> bool:
    return server.is_connected()


def list_tabs() -> dict[str, Any]:
    r = server.send_request(proto.ACTION_LIST_TABS)
    if not r["ok"]:
        return {"available": False, "reason": r.get("error"), "tabs": []}
    return {"available": True, "tabs": (r["result"] or {}).get("tabs", [])}


def snapshot(tab_id: Optional[str] = None, *, goal: str = "") -> dict[str, Any]:
    r = server.send_request(proto.ACTION_SNAPSHOT, {"tab_id": tab_id, "goal": goal})
    if not r["ok"]:
        return {"available": False, "reason": r.get("error")}
    _rev["n"] += 1
    snap = pas.normalize_snapshot(r["result"], revision=_rev["n"])
    snap["available"] = True
    return snap


def click(ref: str) -> dict[str, Any]:
    return _act(proto.ACTION_CLICK, {"ref": ref})


def type_text(ref: str, text: str) -> dict[str, Any]:
    return _act(proto.ACTION_TYPE, {"ref": ref, "text": text})


def press_key(ref: str, key: str) -> dict[str, Any]:
    return _act(proto.ACTION_KEY, {"ref": ref, "key": key})


def scroll(direction: str = "down", amount: int = 1) -> dict[str, Any]:
    return _act(proto.ACTION_SCROLL, {"direction": direction, "amount": amount})


def media_state(tab_id: Optional[str] = None) -> dict[str, Any]:
    r = server.send_request(proto.ACTION_MEDIA, {"tab_id": tab_id})
    if not r["ok"]:
        return {"available": False, "reason": r.get("error")}
    m = (r["result"] or {}).get("media", r["result"])
    return {"available": True, "playing": bool(m.get("playing")),
            "paused": bool(m.get("paused")), "current_time": float(m.get("current_time", 0) or 0),
            "duration": float(m.get("duration", 0) or 0)}


def _act(action: str, params: dict) -> dict[str, Any]:
    r = server.send_request(action, params)
    if not r["ok"]:
        return {"success": False, "reason": r.get("error")}
    res = r["result"] or {}
    return {"success": bool(res.get("ok", True)), **res}
