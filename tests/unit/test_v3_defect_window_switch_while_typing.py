"""A defect found while preparing the v3 held-out evaluation (2026-11-30), first recorded as a
strict expected failure against the frozen implementation (6ef52199), now fixed and kept as a
regression test.

When another WINDOW comes to the front while the fill types key by key, the typing does stop
(no character after the switch - safe), but the result reports the wrong outcome:

  - the field has no value pattern: `not_dispatched`, executed False, although keys were sent;
  - the value write had been refused first: `confirmed_failed` via `uia_value`.

Required (v3 §4.4, v4 §4.4): partial typing is reported as partial or uncertain, by the
keyboard path, with the characters sent; the keyboard's result is never replaced by the value
write before it. Offline: every key, window and UIA object is a stand-in.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.browser import action_outcome as ao
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge
from app.desktop.drivers import keyboard
from app.runtime import input_gate


@pytest.fixture(autouse=True)
def _fresh_gate():
    input_gate.reset_for_tests()
    yield
    input_gate.reset_for_tests()
    import gc

    gc.collect()


def _typing_until_another_window(monkeypatch, set_value: dict, after: int) -> dict:
    real = keyboard._structs
    state = {"typed": 0}

    def fake():
        c, inp, kb, _u = real()
        return c, inp, kb, SimpleNamespace(SendInput=lambda n, a, s: n, GetForegroundWindow=lambda: 900,
                                           GetAncestor=lambda h, f: 900)

    monkeypatch.setattr(keyboard, "_structs", fake)
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    monkeypatch.setattr(keyboard, "_front_is", lambda u, w: state["typed"] < after)
    monkeypatch.setattr(bridge, "focused_value", lambda w: {"available": True, "role": "edit", "password": False})
    monkeypatch.setattr(bridge, "focused_identity", lambda w: {"available": True, "runtime_id": "A"})
    monkeypatch.setattr(bridge, "focus_is", lambda w, rid: "")
    monkeypatch.setattr(bridge, "value_of", lambda h, rid: {"available": True, "value": "abc"})
    real_dispatch = input_gate.dispatch

    def counting(kind, detail, fn, **kw):
        if kind == "key_text":
            state["typed"] += 1
        return real_dispatch(kind, detail, fn, **kw)

    monkeypatch.setattr(input_gate, "dispatch", counting)
    monkeypatch.setattr(keyboard, "press_key", lambda k: True)
    target = {"source": "uia", "ref": "page:0:1#5", "role": "edit", "name": "f", "runtime_id": "A"}
    monkeypatch.setitem(rr._OBS, "fused_elements", [target])
    monkeypatch.setattr(rr, "_revision_of", lambda p: 5)
    monkeypatch.setattr(rr, "_ref_still_means", lambda rev, ref: True)
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"foreground": True})
    monkeypatch.setattr(bridge, "set_page_element_value", lambda h, t, text: dict(set_value))
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "abcdef", "revision": 5})
    r["_typed"] = state["typed"]
    return r


SET_VALUE_OUTCOMES = [
    {"success": False, "error": "value_pattern_unavailable", "focus_on_target": True, "runtime_id": "A"},
    {"success": False, "error": "value_verification_failed", "focus_on_target": True, "runtime_id": "A",
     "value_sent": True},
]


@pytest.mark.parametrize("set_value", SET_VALUE_OUTCOMES, ids=["no_value_pattern", "value_write_refused"])
def test_the_typing_stops_when_another_window_comes_to_the_front(monkeypatch, set_value):
    # What already holds: nothing is typed after the switch, and it is not called success.
    r = _typing_until_another_window(monkeypatch, set_value, after=3)
    assert r["_typed"] == 3 and not r["success"]


@pytest.mark.parametrize("set_value", SET_VALUE_OUTCOMES, ids=["no_value_pattern", "value_write_refused"])
def test_a_window_switch_mid_typing_is_reported_as_a_partial_keyboard_entry(monkeypatch, set_value):
    r = _typing_until_another_window(monkeypatch, set_value, after=3)
    o = r["outcome"]
    assert o["state"] == ao.UNCERTAIN and o["dispatched"] == "partial" and o["path"] == "keyboard"
    assert r.get("executed") is True and int(r.get("chars") or 0) == 3
