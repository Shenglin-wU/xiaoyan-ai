"""The orb can be tucked into a screen edge and slides out when it is needed."""
from __future__ import annotations

import pytest

import app.orb.app as orb

# Screens as (left, top, right, bottom). One 1920 monitor unless a test adds a second.
_SCREENS = [(0, 0, 1920, 1080)]


def _nearest(x, y):
    def dist(r):
        dx = max(r[0] - x, 0, x - r[2])
        dy = max(r[1] - y, 0, y - r[3])
        return dx * dx + dy * dy
    return min(_SCREENS, key=dist)


@pytest.fixture(autouse=True)
def _screens(monkeypatch):
    _SCREENS[:] = [(0, 0, 1920, 1080)]
    monkeypatch.setattr(orb, "_monitor_rect", lambda win, x, y, work=False: _nearest(x, y))
    monkeypatch.setattr(orb, "_virtual_screen", lambda win: (
        min(r[0] for r in _SCREENS), min(r[1] for r in _SCREENS),
        max(r[2] for r in _SCREENS), max(r[3] for r in _SCREENS)))


class _Panel:
    def __init__(self, open_=False):
        self.open = open_

    def state(self):
        return "normal" if self.open else "withdrawn"

    def place_near_orb(self):
        pass


class _Orb:
    """Enough of Orb to run the real dock methods."""

    DOCK_HIDE_DELAY_S = orb.Orb.DOCK_HIDE_DELAY_S
    _pushed_into_edge = orb.Orb._pushed_into_edge
    _dock_positions = orb.Orb._dock_positions
    dock = orb.Orb.dock
    undock = orb.Orb.undock
    _dock_tick = orb.Orb._dock_tick
    _dock_enter = orb.Orb._dock_enter
    _dock_leave = orb.Orb._dock_leave
    _monitor = orb.Orb._monitor

    def __init__(self):
        self._mac = False
        self._size = 168
        self._x, self._y = 900, 500
        self._press = None
        self._dock_side = None
        self._dock_out = True
        self._dock_hover = False
        self._dock_hide_at = 0.0
        self.panel = _Panel()
        self.slides = []
        self.saved = 0

    def winfo_screenwidth(self):
        return 1920

    def _place(self, x, y):
        self._x, self._y = x, y

    def _slide_to(self, x):
        self.slides.append(x)
        self._x = x

    def _save_state(self):
        self.saved += 1


def test_pushing_against_an_edge_tucks_it_there():
    o = _Orb()
    assert o._pushed_into_edge(0) == "left"
    assert o._pushed_into_edge(1919) == "right"
    assert o._pushed_into_edge(900) is None


def test_tucked_leaves_a_strip_on_screen():
    o = _Orb()
    shown, tucked = o._dock_positions("right")
    assert shown + o._size <= 1920 and 1920 - tucked >= 18
    shown, tucked = o._dock_positions("left")
    assert shown >= 0 and tucked + o._size >= 18


def test_it_slides_in_after_a_pause_and_out_when_needed(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(orb.time, "monotonic", lambda: clock[0])
    o = _Orb()
    o.dock("right")
    o._dock_tick(active=False)
    assert o.slides == [], "not straight away"
    clock[0] += 2
    o._dock_tick(active=False)
    assert o.slides[-1] == o._dock_positions("right")[1], "tucked in"
    o._dock_tick(active=True)                       # 小言 starts talking
    assert o.slides[-1] == o._dock_positions("right")[0]
    clock[0] += 5
    o._dock_enter()
    o._dock_tick(active=False)
    assert o._dock_out, "stays out while hovered"
    o.panel.open = True
    o._dock_leave()
    clock[0] += 5
    o._dock_tick(active=False)
    assert o._dock_out, "stays out while the panel is open"


def test_the_side_is_remembered():
    src = orb.__file__
    text = open(src, encoding="utf-8").read()
    assert '"docked": getattr(self, "_dock_side", None)' in text
    assert 'if s.get("docked") in ("left", "right")' in text


def test_it_moves_onto_a_second_monitor_and_tucks_into_its_outer_edge():
    """「我現在是雙螢幕 但我的小言球不能移動到另一個螢幕」."""
    _SCREENS.append((1920, 0, 3840, 1080))
    o = _Orb()
    o._place = orb.Orb._place.__get__(o)
    o.geometry = lambda spec: None
    o._place(2600, 400)
    assert (o._x, o._y) == (2600, 400)                    # not pulled back to 1920 - size
    o._place(5000, 400)
    assert o._x == 3840 - o._size                          # held to the second monitor
    # The edge shared by the two monitors is not an edge to tuck into.
    assert o._pushed_into_edge(1919) is None and o._pushed_into_edge(1921) is None
    assert o._pushed_into_edge(3839) == "right" and o._pushed_into_edge(0) == "left"
    o._place(3400, 400)
    o.dock()                                               # menu: picks the outer edge
    assert o._dock_side == "right"
    shown, tucked = o._dock_positions("right")
    assert shown + o._size <= 3840 and 3840 - tucked >= 18 and tucked > 1920

