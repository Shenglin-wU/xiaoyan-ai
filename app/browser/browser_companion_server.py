"""Companion server broker (開發指令 §二/§四).

A localhost-only message broker between 小言 (sync agent code) and the Companion
browser extension (async WebSocket). The extension connects, authenticates with a
short-lived session token, and answers requests for the AUTHORIZED tab's operable
elements / media state / tab list, or performs click/type.

This module is the transport-agnostic broker (thread-safe request/response with a
correlation id); the WebSocket route in app/api/extension.py wires it to a real
socket. Security: localhost only, token-bound, no cookies/passwords (filtered).
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from typing import Any, Optional

from app.browser import extension_protocol as proto
from app.logging_setup import get_logger

logger = get_logger("app.browser.companion")

# Reentrant: status() holds the lock and calls is_connected() (which also locks).
_LOCK = threading.RLock()
_OUTBOUND: "queue.Queue" = queue.Queue()          # messages to push to the extension
_PENDING: dict[str, dict[str, Any]] = {}          # req_id -> {event, response}
_STATE: dict[str, Any] = {"connected": False, "conn_id": None, "last_seen": 0.0}
_TOKEN: dict[str, str] = {"value": ""}


def session_token() -> str:
    with _LOCK:
        if not _TOKEN["value"]:
            _TOKEN["value"] = proto.new_token()
        return _TOKEN["value"]


def is_connected() -> bool:
    with _LOCK:
        # consider stale after 30s without a heartbeat/response
        return bool(_STATE["connected"] and (time.time() - _STATE["last_seen"]) < 30)


def on_connect(conn_id: str) -> None:
    with _LOCK:
        _STATE.update(connected=True, conn_id=conn_id, last_seen=time.time())
    logger.info("companion extension connected: %s", conn_id)


def on_disconnect(conn_id: str) -> None:
    with _LOCK:
        if _STATE["conn_id"] == conn_id:
            _STATE.update(connected=False, conn_id=None)
    logger.info("companion extension disconnected: %s", conn_id)


def touch() -> None:
    with _LOCK:
        _STATE["last_seen"] = time.time()


def send_request(action: str, params: Optional[dict] = None, *, timeout: float = 8.0) -> dict[str, Any]:
    """Sync: enqueue a request for the extension and block for its response."""
    if not proto.is_action_allowed(action):
        return {"ok": False, "error": "action_not_allowed"}
    if not is_connected():
        return {"ok": False, "error": "extension_not_connected"}
    req_id = uuid.uuid4().hex[:16]
    ev = threading.Event()
    with _LOCK:
        _PENDING[req_id] = {"event": ev, "response": None}
    msg = proto.build_request(req_id, action, params, token=session_token())
    _OUTBOUND.put(msg)
    if not ev.wait(timeout):
        with _LOCK:
            _PENDING.pop(req_id, None)
        return {"ok": False, "error": "extension_timeout"}
    with _LOCK:
        rec = _PENDING.pop(req_id, None)
    resp = (rec or {}).get("response") or {}
    if resp.get("error"):
        return {"ok": False, "error": resp["error"]}
    return {"ok": True, "result": proto.scrub(resp.get("result") or {})}


def pop_outbound(timeout: float = 0.5) -> Optional[dict[str, Any]]:
    """Called by the WS handler to fetch the next message to send to the extension."""
    try:
        return _OUTBOUND.get(timeout=timeout)
    except queue.Empty:
        return None


def deliver(message: dict[str, Any]) -> None:
    """Called by the WS handler when the extension sends a response."""
    touch()
    if message.get("type") != proto.RESPONSE:
        return
    req_id = message.get("id")
    with _LOCK:
        rec = _PENDING.get(req_id)
        if rec is not None:
            rec["response"] = message
            rec["event"].set()


def status() -> dict[str, Any]:
    with _LOCK:
        return {"connected": is_connected(), "conn_id": _STATE["conn_id"],
                "last_seen": _STATE["last_seen"], "pending": len(_PENDING)}
