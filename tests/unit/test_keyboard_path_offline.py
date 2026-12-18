"""The per-character keyboard path, exercised for real against a SIMULATED desktop (2026-11-30, v4).

One stand-in desktop holds two synthetic windows and their fields. Every key the real typing code
sends goes through the real input gate and lands, as the simulated Windows would deliver it, in
the field that has the focus in the window that is in front. Events scheduled at the Nth
character move the focus to another field or another window, remove or disable the field, or
delay what the field reads back. Nothing reaches the real keyboard, mouse or screen.

What is checked is what the owner needs: focus is checked before every character, nothing is
sent after the field is lost, nothing is refocused and continued, a partial entry is reported as
partial / uncertain with the count sent, no text reaches another field or window, and a repeated
request does not silently type it again.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.browser import action_outcome as ao
from app.browser import existing_browser_executor as ebx
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge
from app.desktop.drivers import keyboard
from app.runtime import input_gate
from app.tools import browser as bt
from app.tools import registry

registry.ensure_loaded()

TEXT = "王小明測試資料甲"


class Desk:
    """Two synthetic windows: 900 (the page, fields A and B) and 901 (another window, field X)."""

    def __init__(self):
        self.windows = {900: {"focus": "A", "fields": {"A": "", "B": ""}}, 901: {"focus": "X", "fields": {"X": ""}}}
        self.front = 900
        self.gone: set[str] = set()
        self.disabled: set[str] = set()
        self.at: dict[int, callable] = {}
        self.typed = 0
        self.text = ""
        self.selected = False
        self.reads_hidden = 0             # how many reads of the field still show the old value
        self.shown_instead = None         # what the field reads back instead of its value

    def field_of(self, rid):
        for w, d in self.windows.items():
            if rid in d["fields"]:
                return w, d
        return None, None

    # -- what the simulated Windows delivers ----------------------------------------------
    def key(self, index: int):
        w = self.windows[self.front]
        rid = w["focus"]
        if rid in self.gone or rid in self.disabled:
            return
        ch = self.text[index - 1]
        if self.selected:
            w["fields"][rid] = ch
            self.selected = False
        else:
            w["fields"][rid] += ch
        self.typed += 1
        if self.typed in self.at:
            self.at[self.typed](self)

    # -- what UIA answers -------------------------------------------------------------------
    def focus_is(self, window, rid):
        if self.front != int(window):
            return "focus_window_changed"
        if rid in self.gone:
            return "target_gone"
        if rid in self.disabled:
            return "target_disabled"
        return "" if self.windows[int(window)]["focus"] == rid else "focus_moved"

    def value_of(self, handle, rid):
        if rid in self.gone:
            return {"available": False, "reason": "target_gone"}
        _w, d = self.field_of(rid)
        if self.reads_hidden > 0:
            self.reads_hidden -= 1
            return {"available": True, "value": ""}
        if self.shown_instead is not None:
            return {"available": True, "value": self.shown_instead}
        return {"available": True, "value": d["fields"][rid]}


@pytest.fixture
def desk(monkeypatch):
    input_gate.reset_for_tests()
    d = Desk()
    real = keyboard._structs

    def fake():
        c, inp, kb, _u = real()
        return c, inp, kb, SimpleNamespace(SendInput=lambda n, a, s: n, GetForegroundWindow=lambda: d.front,
                                           GetAncestor=lambda h, f: h)

    monkeypatch.setattr(keyboard, "_structs", fake)
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    monkeypatch.setattr(keyboard, "_front_is", lambda u, w: d.front == int(w))
    real_dispatch = input_gate.dispatch

    def deliver(kind, detail, fn, **kw):
        out = real_dispatch(kind, detail, fn, **kw)
        if kind == "key_text":
            d.key(int(str(detail).split()[1].split("/")[0]))
        return out

    monkeypatch.setattr(input_gate, "dispatch", deliver)

    def press(k):
        real_dispatch("key_press", str(k), lambda: True)
        if str(k).lower() == "ctrl+a":
            d.selected = True
        return True

    monkeypatch.setattr(keyboard, "press_key", press)
    monkeypatch.setattr(bridge, "focused_value", lambda w: {"available": True, "role": "edit", "password": False})
    monkeypatch.setattr(bridge, "focused_identity",
                        lambda w: {"available": True, "runtime_id": d.windows[d.front]["focus"]})
    monkeypatch.setattr(bridge, "focus_is", d.focus_is)
    monkeypatch.setattr(bridge, "value_of", d.value_of)
    clock = {"t": 0.0}
    monkeypatch.setattr(ebx.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(ebx.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + float(s)))
    monkeypatch.setattr(ebx, "READ_BACK_WAIT_S", 1.0)
    # The page read the fill works from: field A of window 900, which ignores a written value.
    target = {"source": "uia", "ref": "page:0:1#5", "role": "edit", "name": "姓名", "runtime_id": "A"}
    monkeypatch.setitem(rr._OBS, "fused_elements", [target])
    monkeypatch.setattr(rr, "_revision_of", lambda p: 5)
    monkeypatch.setattr(rr, "_ref_still_means", lambda rev, ref: True)
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"foreground": True})
    d.set_value = {"success": False, "error": "value_pattern_unavailable", "focus_on_target": True, "runtime_id": "A"}
    monkeypatch.setattr(bridge, "set_page_element_value", lambda h, t, text: dict(d.set_value))
    yield d
    input_gate.reset_for_tests()
    import gc

    gc.collect()


def _fill(d, text=TEXT):
    d.text = text
    return rr._fill_target("900", {"target_ref": "page:0:1#5", "text": text, "revision": 5})


def _ledger_after_last_key():
    led = input_gate.ledger()
    keys = [i for i, r in enumerate(led) if r["kind"] == "key_text"]
    return led[keys[-1] + 1:] if keys else led


def _assert_partial(r, n):
    o = r["outcome"]
    assert not r["success"] and r["executed"] is True and r["chars"] == n
    assert o["state"] == ao.UNCERTAIN and o["dispatched"] == "partial" and o["path"] == "keyboard"
    assert o["chars_sent"] == n
    # Nothing sent after the field was lost, nothing refocused.
    assert not [x for x in _ledger_after_last_key() if x["kind"] in ("key_text", "uia_set_focus", "window_focus")]


@pytest.mark.parametrize("after", [1, 4])
def test_focus_moves_to_another_field(desk, after):
    desk.at[after] = lambda d: d.windows[900].__setitem__("focus", "B")
    r = _fill(desk)
    _assert_partial(r, after)
    assert desk.windows[900]["fields"]["A"] == TEXT[:after] and desk.windows[900]["fields"]["B"] == ""


def test_focus_moves_to_another_window(desk):
    desk.at[3] = lambda d: setattr(d, "front", 901)
    r = _fill(desk)
    _assert_partial(r, 3)
    assert r["error_type"] == "focus_moved_away" and r["outcome"]["stopped_because"] == "another_window_in_front"
    assert desk.windows[901]["fields"]["X"] == ""                      # no text reached the other window


@pytest.mark.parametrize("what", ["gone", "disabled"])
def test_the_field_disappears_or_is_disabled(desk, what):
    desk.at[2] = lambda d: getattr(d, what).add("A")
    r = _fill(desk)
    _assert_partial(r, 2)
    assert r["outcome"]["stopped_because"] in ("target_gone", "target_disabled")


def test_focus_already_gone_before_the_first_character_sends_no_text(desk):
    desk.windows[900]["focus"] = "B"                                   # not on the intended field
    r = _fill(desk)
    assert r["outcome"]["state"] == ao.NOT_DISPATCHED and desk.typed == 0
    assert [x["kind"] for x in input_gate.ledger()] == []


def test_a_read_back_that_shows_late_is_confirmed_without_typing_again(desk):
    desk.reads_hidden = 3                                              # the page shows the value a moment later
    r = _fill(desk)
    assert r["success"] and r["verified"] and r["outcome"]["state"] == ao.CONFIRMED_SUCCESS
    assert desk.typed == len(TEXT)                                     # typed once, only read again


def test_a_read_back_that_differs_is_failed(desk):
    desk.shown_instead = "王小明"                                       # the page kept only part of it
    r = _fill(desk)
    assert not r["success"] and r["outcome"]["state"] == ao.CONFIRMED_FAILED
    assert r["outcome"]["path"] == "keyboard" and r["executed"] is True and desk.typed == len(TEXT)


def test_a_refused_value_write_then_the_keyboard_decides(desk):
    desk.set_value = {"success": False, "error": "value_verification_failed", "focus_on_target": True,
                      "runtime_id": "A", "value_sent": True}
    r = _fill(desk)
    o = r["outcome"]
    assert r["success"] and o["state"] == ao.CONFIRMED_SUCCESS and o["path"] == "keyboard"
    assert o["set_value_error"] == "value_verification_failed"
    desk.windows[900]["fields"]["A"] = ""
    desk.typed = 0
    desk.at[2] = lambda d: setattr(d, "front", 901)
    r = _fill(desk)
    # The keyboard's partial result, never the earlier refused write.
    assert r["outcome"]["path"] == "keyboard" and r["outcome"]["state"] == ao.UNCERTAIN
    assert r["error_type"] == "focus_moved_away" and r["chars"] == 2


def test_an_unknown_count_is_said_as_unknown():
    o = rr.keyboard_fill_outcome({"success": False, "error_type": "send_input_failed", "chars_known": False,
                                  "chars": 3}, {})
    assert o["state"] == ao.UNCERTAIN and o["dispatched"] == "unknown" and o["chars_sent"] is None


def test_the_tool_reports_the_partial_entry(desk, monkeypatch):
    desk.at[3] = lambda d: setattr(d, "front", 901)
    desk.text = TEXT
    monkeypatch.setattr(bt.runtime_router, "execute", lambda a, p, timeout=0: rr._fill_target("900", p))
    r = registry.get("browser_type").handler({"target_ref": "page:0:1#5", "text": TEXT, "revision": 5})
    assert not r.success and r.executed is True and r.verified is False
    assert r.data["outcome"]["dispatched"] == "partial" and r.data["outcome"]["chars_sent"] == 3


def test_typing_at_the_cursor_reports_the_same_way(desk, monkeypatch):
    desk.at[2] = lambda d: d.windows[900].__setitem__("focus", "B")
    desk.text = TEXT
    monkeypatch.setattr(bt.runtime_router, "execute",
                        lambda a, p, timeout=0: {"action": "type", **ebx.type_text(p["text"], window=900)})
    r = registry.get("browser_type").handler({"text": TEXT})
    assert not r.success and r.executed is True
    assert r.data["outcome"]["state"] == ao.UNCERTAIN and r.data["outcome"]["chars_sent"] == 2
    assert desk.windows[900]["fields"]["B"] == ""


def test_a_partial_entry_asked_again_is_not_typed_again(desk, monkeypatch):
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider

    desk.at[3] = lambda d: setattr(d, "front", 901)
    desk.text = TEXT
    monkeypatch.setattr(bt.runtime_router, "execute", lambda a, p, timeout=0: rr._fill_target("900", p))
    call = ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "page:0:1#5", "text": TEXT,
                                                                  "revision": 5}, "t")])
    provider = ScriptedProvider([call, call, call, ProviderResponse(text="打到一半，我先看一下畫面。")])
    monkeypatch.setattr(loop.executor, "run_tool",
                        lambda name, args, **kw: registry.get(name).handler(registry.get(name).payload_mapper(args)))
    res = loop.run_tool_loop(provider, "幫我在姓名欄打王小明測試資料甲", conversation_id="partial-again", max_steps=6)
    assert desk.typed == 3                                             # never resumed, never retried
    held = [s for s in res["steps"] if "沒有再送一次" in s.get("summary", "")]
    assert held and not any(s.get("verified") for s in held)
    assert desk.windows[901]["fields"]["X"] == ""
