"""Companion-extension protocol (開發指令 §二/§三/§四).

The message schema + a short-lived localhost session token shared between 小言 and
the Companion browser extension (running in the user's NORMAL Chrome/Edge). The
extension only ever returns the AUTHORIZED tab's operable structure + media state —
never cookies, passwords, or unauthorized tabs. Pure + offline-testable.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any, Optional

REQUEST = "request"
RESPONSE = "response"
EVENT = "event"

# Actions the app asks the extension to perform (authorized tab only).
ACTION_LIST_TABS = "list_tabs"
ACTION_SNAPSHOT = "snapshot"        # operable elements + media of a tab
ACTION_CLICK = "click"
ACTION_TYPE = "type"
ACTION_KEY = "key"
ACTION_SCROLL = "scroll"
ACTION_MEDIA = "media"
ALLOWED_ACTIONS = {ACTION_LIST_TABS, ACTION_SNAPSHOT, ACTION_CLICK, ACTION_TYPE,
                   ACTION_KEY, ACTION_SCROLL, ACTION_MEDIA}

# Data the extension must NEVER send (defense-in-depth filter, §四).
_FORBIDDEN_KEYS = ("cookie", "cookies", "password", "passwd", "credential",
                   "autofill", "creditcard", "card_number", "token_value")

_TOKEN_TTL_S = 3600


def new_token() -> str:
    return secrets.token_urlsafe(24)


def make_signed(token: str, *, secret: bytes, now: Optional[float] = None) -> str:
    exp = int((now if now is not None else time.time()) + _TOKEN_TTL_S)
    sig = hmac.new(secret, f"{token}:{exp}".encode(), hashlib.sha256).hexdigest()[:24]
    return f"{token}.{exp}.{sig}"


def verify_signed(value: str, *, secret: bytes, now: Optional[float] = None) -> dict[str, Any]:
    try:
        token, exp_s, sig = value.split(".")
    except Exception:  # noqa: BLE001
        return {"valid": False, "reason": "malformed"}
    expected = hmac.new(secret, f"{token}:{exp_s}".encode(), hashlib.sha256).hexdigest()[:24]
    if not hmac.compare_digest(sig, expected):
        return {"valid": False, "reason": "bad_signature"}
    if (now if now is not None else time.time()) >= int(exp_s):
        return {"valid": False, "reason": "expired"}
    return {"valid": True, "token": token}


def build_request(req_id: str, action: str, params: Optional[dict] = None,
                  token: str = "") -> dict[str, Any]:
    return {"type": REQUEST, "id": req_id, "action": action,
            "params": params or {}, "token": token}


def build_response(req_id: str, result: Optional[dict] = None,
                   error: Optional[str] = None) -> dict[str, Any]:
    return {"type": RESPONSE, "id": req_id, "result": result or {}, "error": error}


def is_action_allowed(action: str) -> bool:
    return action in ALLOWED_ACTIONS


def scrub(payload: Any) -> Any:
    """Strip any forbidden (cookie/password/credential) keys the extension might
    accidentally include — defense in depth (§四)."""
    if isinstance(payload, dict):
        return {k: scrub(v) for k, v in payload.items()
                if not any(f in k.lower() for f in _FORBIDDEN_KEYS)}
    if isinstance(payload, list):
        return [scrub(v) for v in payload]
    return payload


def normalize_element(raw: dict, *, revision: int, index: int) -> dict[str, Any]:
    """One operable element from the extension -> the agent's element shape."""
    bounds = raw.get("bounds")
    if not (isinstance(bounds, list) and len(bounds) == 4):
        bounds = None
    return {
        "ref": raw.get("ref") or f"ext:{revision}:{index}",
        "role": str(raw.get("role", "")),
        "name": str(raw.get("name", "") or raw.get("text", "")),
        "text": str(raw.get("text", "")),
        "bounds": bounds,
        "visible": bool(raw.get("visible", True)),
        "enabled": bool(raw.get("enabled", True)),
    }
