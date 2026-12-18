"""On a laptop the chat panel covered the ball and the ball could not be moved.

The panel (350x520) was tried above the ball, then below; on a short screen neither
fits, and it was pushed back on screen right over the ball - raised last, so the ball
could not be grabbed (owner, 2026-10-15).
"""

from __future__ import annotations

import app.orb.app as orb


def _covers(spot, size, ball):
    x, y = spot
    w, h = size
    ox, oy, sz = ball
    return min(x + w, ox + sz) > max(x, ox) and min(y + h, oy + sz) > max(y, oy)


def test_a_big_screen_keeps_the_panel_above_the_ball():
    ball = (1500, 700, 64)
    spot = orb._panel_spot(ball, (0, 0, 1920, 1040), 350, 520)
    assert spot == (1357, 174), "unchanged where it already fitted"


def test_a_short_laptop_screen_puts_the_panel_beside_the_ball():
    work = (0, 0, 1280, 680)                     # 1920x1080 at 150 %, taskbar off
    for ball in [(1100, 300, 64), (120, 300, 64), (600, 330, 64), (1180, 560, 64)]:
        spot = orb._panel_spot(ball, work, 350, 520)
        assert not _covers(spot, (350, 520), ball), (ball, spot)
        x, y = spot
        assert 0 <= x and x + 350 <= 1280 and 0 <= y and y + 520 <= 680, "stays on screen"


def test_the_side_with_more_room_comes_first():
    work = (0, 0, 1280, 680)
    x, _ = orb._panel_spot((1100, 300, 64), work, 350, 520)
    assert x < 1100, "ball on the right: panel to its left"
    x, _ = orb._panel_spot((120, 300, 64), work, 350, 520)
    assert x > 120 + 64, "ball on the left: panel to its right"


def test_when_nothing_clears_the_ball_the_least_covering_spot_wins():
    work = (0, 0, 400, 560)                       # smaller than the panel plus the ball
    ball = (170, 250, 64)
    spot = orb._panel_spot(ball, work, 350, 520)
    others = [(8, 32), (8, 8)]
    def covered(s):
        x, y = s
        return (max(0, min(x + 350, 234) - max(x, 170)) * max(0, min(y + 520, 314) - max(y, 250)))
    assert covered(spot) <= min(covered(o) for o in others)


class _Ball:
    def __init__(self):
        self._size, self._x, self._y = 64, 1100, 300
        self.lifted = 0

    def lift(self):
        self.lifted += 1


class _Panel:
    W, H = 350, 520
    _maximised = False
    place_near_orb = orb.ChatPanel.place_near_orb
    _keep_orb_reachable = orb.ChatPanel._keep_orb_reachable

    def __init__(self):
        self.orb = _Ball()
        self.geo = ""

    def geometry(self, spec=None):
        self.geo = spec or self.geo
        return self.geo


def test_the_ball_is_raised_above_its_panel(monkeypatch):
    monkeypatch.setattr(orb, "_monitor_rect", lambda *a, **k: (0, 0, 1280, 680))
    p = _Panel()
    p.place_near_orb()
    assert p.orb.lifted == 1, "the ball must stay grabbable even if the panel overlaps it"
