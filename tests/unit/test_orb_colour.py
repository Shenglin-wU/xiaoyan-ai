"""The ball's colour is the owner's choice (a user, 2026-11-02: 「希望可以改變小言球的顏色
是否可以做調色盤」): named colours or any picked colour, remembered across restarts."""

from __future__ import annotations

import colorsys

import pytest

from app.orb import render


@pytest.fixture(autouse=True)
def _back_to_blue():
    yield
    render.set_tint(render.DEFAULT_TINT)


def _hue(rgb):
    return colorsys.rgb_to_hls(*(v / 255 for v in rgb))[0]


def test_a_named_colour_turns_every_part_of_the_ball():
    blue = (render.SPHERE_MID, render.HUD_BLUE, render.HALO, render.CTR)
    assert render.set_tint("櫻花粉") == "櫻花粉"
    pink = (render.SPHERE_MID, render.HUD_BLUE, render.HALO, render.CTR)
    assert all(a != b for a, b in zip(blue, pink))
    assert abs(_hue(render.SPHERE_MID) - 0.92) < 0.02
    # The shading is kept: the light stays lighter than the dark.
    assert sum(render.SPHERE_LIGHT) > sum(render.SPHERE_MID) > sum(render.SPHERE_DARK)


def test_a_picked_colour_and_unknown_values():
    assert render.set_tint("#00a000") == "#00a000"
    assert abs(_hue(render.SPHERE_MID) - 1 / 3) < 0.02
    assert render.set_tint("不是顏色") == render.DEFAULT_TINT
    assert render.SPHERE_MID == (63, 162, 245)        # the design blue, exactly
    assert render.tint_of("#zzzzzz") is None and render.tint_of(None) is None


def test_the_ball_is_drawn_in_its_colour():
    render.set_tint("金黃")
    frame = render.LiveOrb(84, 1).frame(render.Pose())
    r, g, b, _a = frame.getpixel((42, 42))
    assert r > b and g > b                               # a yellow core, not blue


def test_the_colour_menu_redraws_and_remembers(monkeypatch):
    from app.orb import app as orb_app

    saved, drawn = [], []

    class Stub:
        _tint = render.DEFAULT_TINT
        _save_state = lambda self: saved.append(self._tint)
        _redraw_frames = lambda self: drawn.append(render.current_tint())

    s = Stub()
    orb_app.Orb.set_tint(s, "薄荷綠")
    assert s._tint == "薄荷綠" and saved == ["薄荷綠"] and drawn == ["薄荷綠"]
