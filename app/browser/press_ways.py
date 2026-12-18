"""Which way of pressing a page control has worked, kept per site and kind of control.

Some page controls listen only for the mouse going down: a press through accessibility
(UIA Invoke) is accepted and nothing happens (Facebook's category list, measured live
2026-12-07 - Invoke did nothing, the checked real click chose the option). When that has
been seen, the same kind of control on the same site can be clicked for real first next
time, instead of pressing, waiting seconds for nothing, and then clicking.

What is kept - and what never is:
  * the site (registrable host), the control's kind (listitem / option / radio / tabitem /
    treeitem / menuitem) and the kind of what holds it (a list, a menu…);
  * counts: pressed and it worked, pressed and ignored, clicked and it worked, clicked and
    nothing happened; when each last happened; the window's DPI at the last success;
  * NEVER a position or coordinate (every click finds its target again on the page as it
    is), never the control's name or what it said, never an account, page text or picture.

Only the kinds of control that can safely be pressed again are recorded (the caller decides
that per control, by its kind AND its own name - runtime_router._why_not_click_again); a
button, a send / publish / delete / pay control is never recorded and never clicked a
second way. A refusal (covered, moving, not on screen) records nothing: it says something
about the screen at that moment, not about how the control takes a press. A real click
that did nothing counts against the preference, and two in a row end it.

Kept in DATA_ROOT (each Windows user has their own); nothing is shared between users."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

KEEP_DAYS = 30                 # a way not seen working for this long is not used
PREFER_AFTER_IGNORED = 2       # Invoke ignored this many times (each time the real click worked)
DROP_AFTER_FAILS = 2           # the real click doing nothing this many times in a row ends it
MAX_ENTRIES = 300

# What may be noted (anything else is refused, so a caller cannot widen what is kept).
INVOKE_OK = "invoke_ok"
INVOKE_IGNORED = "invoke_ignored"
MOUSE_OK = "mouse_ok"
MOUSE_NO_EFFECT = "mouse_no_effect"
_OUTCOMES = (INVOKE_OK, INVOKE_IGNORED, MOUSE_OK, MOUSE_NO_EFFECT)

# The kinds of control this is ever about (the same set runtime_router lets be clicked again).
KINDS = frozenset({"listitem", "option", "radio", "tabitem", "treeitem", "menuitem"})

_LOCK = threading.Lock()


def _file() -> Path:
    from app.paths import DATA_ROOT

    return Path(DATA_ROOT) / "experience" / "press_ways.json"


def key_for(host: str, role: str, container: str = "") -> str:
    """'' when there is nothing to key on (no site, or a kind of control never recorded)."""
    host = str(host or "").strip().lower()
    role = str(role or "").strip().lower()
    if not host or role not in KINDS:
        return ""
    container = "".join(ch for ch in str(container or "").strip().lower() if ch.isalnum())[:20]
    return f"{host}|{role}|{container}"


def site_of(url: str) -> str:
    """The registrable site of an address ('' when it has none)."""
    try:
        from app.browser import site_profiles

        return site_profiles.registrable(site_profiles.host_of(str(url or "")))
    except Exception:  # noqa: BLE001
        return ""


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - nothing kept yet, or unreadable: start empty
        return {}


def _save(data: dict[str, Any]) -> None:
    from app.files import atomic

    if len(data) > MAX_ENTRIES:
        newest = sorted(data.items(), key=lambda kv: float(kv[1].get("last_seen") or 0), reverse=True)
        data = dict(newest[:MAX_ENTRIES])
    atomic.write_text(_file(), json.dumps(data, ensure_ascii=False, indent=1))


def note(key: str, outcome: str, *, dpi: int | None = None, now: Optional[float] = None) -> bool:
    """Count one observed outcome for this site and kind of control. Returns whether it was
    kept (an empty key or an outcome not in the list keeps nothing)."""
    if not key or outcome not in _OUTCOMES:
        return False
    t = float(now if now is not None else time.time())
    with _LOCK:
        data = _load()
        e = data.get(key) or {"first_seen": t}
        e[outcome] = int(e.get(outcome) or 0) + 1
        e["last_seen"] = t
        if outcome == MOUSE_OK:
            e["fails_in_a_row"] = 0
            e["last_verified"] = t
            if dpi:
                e["dpi"] = int(dpi)
        elif outcome == MOUSE_NO_EFFECT:
            e["fails_in_a_row"] = int(e.get("fails_in_a_row") or 0) + 1
        elif outcome == INVOKE_OK:
            e["last_invoke_ok"] = t
            e["last_verified"] = t
        elif outcome == INVOKE_IGNORED:
            e["last_invoke_ignored"] = t
        data[key] = e
        try:
            _save(data)
        except Exception:  # noqa: BLE001 - never break a press over a note
            return False
    return True


def prefers_real_click(key: str, *, now: Optional[float] = None) -> bool:
    """Has a checked real click been the way that works here - Invoke ignored at least
    PREFER_AFTER_IGNORED times with the real click working, not given up on (two clicks in a
    row that did nothing), seen working within KEEP_DAYS, and Invoke not seen working since?"""
    if not key:
        return False
    t = float(now if now is not None else time.time())
    e = _load().get(key) or {}
    if int(e.get(INVOKE_IGNORED) or 0) < PREFER_AFTER_IGNORED or int(e.get(MOUSE_OK) or 0) < 1:
        return False
    if int(e.get("fails_in_a_row") or 0) >= DROP_AFTER_FAILS:
        return False
    if t - float(e.get("last_verified") or 0) > KEEP_DAYS * 86400:
        return False
    if float(e.get("last_invoke_ok") or 0) > float(e.get("last_invoke_ignored") or 0):
        return False
    return True


def listing() -> list[dict[str, Any]]:
    """What is kept, for a look (site, kind, counts, when) - nothing else exists to show."""
    out = []
    for key, e in _load().items():
        host, role, container = (key.split("|") + ["", "", ""])[:3]
        out.append({"site": host, "kind": role, "inside": container,
                    "prefers_real_click": prefers_real_click(key), **{k: e.get(k) for k in _OUTCOMES}})
    return out


def forget(site: str = "") -> int:
    """Forget what is kept (for one site, or all). Returns how many entries went."""
    with _LOCK:
        data = _load()
        keep = {k: v for k, v in data.items() if site and not k.startswith(str(site).lower() + "|")}
        gone = len(data) - len(keep)
        try:
            _save(keep)
        except Exception:  # noqa: BLE001
            return 0
        return gone
