"""放大後看起來沒放大、而且縮不回來。

The panel is clipped to a rounded rectangle with Win32 SetWindowRgn, and that
region lives in window pixels. `toggle_maximise` changed the geometry but never
rebuilt the region, so Windows kept cropping a 1920x1032 window to the old
350x520 rectangle: the panel looked the same size, and the restore button — now
off at the right edge of the real window — was outside the visible crop, which
is why it could not be put back either.

Measured on this machine before the fix:
    WITHOUT rebuild  small: 350x520 clip=350x520  ->  big: 1920x1032 clip=350x520
    WITH rebuild     small: 350x520 clip=350x520  ->  big: 1920x1032 clip=1920x1032

These pin the three moves that keep the clip in step with the size, without
needing a real window.
"""

from __future__ import annotations

import app.orb.app as orb


class _Msgs:
    def __init__(self):
        self.relaid = 0

    def relayout(self):
        self.relaid += 1


class _Btn:
    def __init__(self):
        self.text = orb._icon("maximise")[0]

    def configure(self, **kw):
        self.text = kw.get("text", self.text)


class _Panel:
    """Enough of ChatPanel to run the real methods."""

    W, H = 350, 520
    MIN_W, MIN_H = orb.ChatPanel.MIN_W, orb.ChatPanel.MIN_H

    def __init__(self):
        self._maximised = False
        self.msgs = _Msgs()
        self.maximise_btn = _Btn()
        self.geo = "350x520+80+80"
        self.orb = type("_Orb", (), {"_size": 64, "_x": 1500, "_y": 700})()

    # tk.Toplevel surface the methods actually touch
    def update_idletasks(self):
        pass

    def geometry(self, spec=None):
        if spec is None:
            return self.geo
        self.geo = spec
        return spec

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080

    def winfo_width(self):
        return int(self.geo.split("x")[0])

    def winfo_height(self):
        return int(self.geo.split("x")[1].split("+")[0])

    _reflow = orb.ChatPanel._reflow
    toggle_maximise = orb.ChatPanel.toggle_maximise
    place_near_orb = orb.ChatPanel.place_near_orb
    _keep_orb_reachable = orb.ChatPanel._keep_orb_reachable
    _resize_start = orb.ChatPanel._resize_start
    _resize_drag = orb.ChatPanel._resize_drag
    _resize_end = orb.ChatPanel._resize_end


def _spy(monkeypatch):
    seen = []
    monkeypatch.setattr(orb, "_round_corners", lambda win, r=18: seen.append(r))
    return seen


def test_reflow_rebuilds_the_clip_region(monkeypatch):
    seen = _spy(monkeypatch)
    p = _Panel()
    p._reflow()
    assert seen, "a resize that does not rebuild the region leaves Windows cropping the old rectangle"
    assert p.msgs.relaid == 1, "bubbles re-wrap to the new width too"


def test_both_directions_reshape_the_window(monkeypatch):
    seen = _spy(monkeypatch)
    p = _Panel()

    p.toggle_maximise()
    assert p._maximised is True
    assert p.geo == "1920x1032+0+0"
    assert (p.W, p.H) == (1920, 1032), "the panel's own width must follow, or bubbles keep a 350px column"
    assert len(seen) == 1, "grew without re-clipping"

    p.toggle_maximise()
    assert p._maximised is False
    assert p.geo == "350x520+80+80", "goes back to where it was"
    assert (p.W, p.H) == (350, 520)
    assert len(seen) == 2, "shrank without re-clipping"


def test_reopening_does_not_drag_a_maximised_panel_back_to_the_ball(monkeypatch):
    seen = _spy(monkeypatch)
    p = _Panel()
    p.toggle_maximise()
    before = p.geo
    p.place_near_orb()          # runs on every show()
    assert p.geo == before, "a full-screen panel stays full-screen when reopened"
    assert len(seen) == 2, "and is re-clipped to its current size"


class _Ev:
    def __init__(self, x, y):
        self.x_root, self.y_root = x, y


def _drag(p, dx, dy):
    p._resize_start(_Ev(0, 0), "se")
    p._resize_drag(_Ev(dx, dy))
    p._resize_end()


def test_maximise_fits_the_monitor_work_area_not_a_guess(monkeypatch):
    """The old code was screenwidth x (screenheight - 48) pinned at 0,0.

    Measured on this machine the taskbar is 40px, so that guess left a dead strip;
    on a second monitor or a side taskbar it is the wrong rectangle entirely.
    """
    _spy(monkeypatch)
    monkeypatch.setattr(orb, "_work_area", lambda win: (1920, 130, 1600, 860))
    p = _Panel()
    p.toggle_maximise()
    assert p.geo == "1600x860+1920+130", "fills the monitor it is on, at that monitor's origin"
    assert (p.W, p.H) == (1600, 860)


def test_work_area_falls_back_to_the_screen_when_windows_cannot_say():
    class _NoHandle:
        def winfo_screenwidth(self):
            return 1280

        def winfo_screenheight(self):
            return 800

    assert orb._work_area(_NoHandle()) == (0, 0, 1280, 752)


def test_dragging_the_grip_resizes_and_reshapes(monkeypatch):
    seen = _spy(monkeypatch)
    p = _Panel()
    _drag(p, 260, 120)
    assert (p.W, p.H) == (610, 640)
    assert p.geo.startswith("610x640")
    assert seen, "the clip has to follow a hand resize too"


def test_a_hand_resize_will_not_shrink_past_usable(monkeypatch):
    _spy(monkeypatch)
    p = _Panel()
    _drag(p, -900, -900)
    assert (p.W, p.H) == (p.MIN_W, p.MIN_H)


def test_a_size_the_user_chose_is_no_longer_maximised(monkeypatch):
    """Otherwise the restore button snaps back to a geometry they already left."""
    _spy(monkeypatch)
    p = _Panel()
    p.toggle_maximise()
    _drag(p, -400, -200)
    assert p._maximised is False
    assert p.maximise_btn.text == orb._icon("maximise")[0]
    before = p.geo
    p.place_near_orb()
    assert p.geo != before, "and it goes back to following the ball"
