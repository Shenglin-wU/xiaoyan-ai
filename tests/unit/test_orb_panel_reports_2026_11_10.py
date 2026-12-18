"""Owner, 2026-11-10 evening (with screenshots):

「我把文字框放大 會遮擋到小言球」, 「我還需要可以調整 文字訊息的文字大小 有的使用者看不到字」,
「我調整一些顏色小言球不會變色」."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.orb import app as orb_app
from app.orb import render


@pytest.fixture(autouse=True)
def _design_blue_and_standard_text():
    yield
    render.set_tint(None)
    orb_app.set_text_size(0)


def _mid(colour):
    render.set_tint(colour)
    return render.SPHERE_MID


def test_black_white_and_grey_are_three_different_balls():
    black, grey, white = _mid("#000000"), _mid("#808080"), _mid("#ffffff")
    assert sum(black) < sum(grey) < sum(white)
    assert sum(white) - sum(black) > 250, "black and white used to be the same grey ball"


def test_navy_is_darker_than_sky_blue():
    assert sum(_mid("#0b1f6b")) < sum(_mid("#3fa2f5")) - 120


def test_a_picked_colour_near_the_designs_lightness_keeps_the_shading_as_it_was():
    assert render.tint_of("#3fa2f5")[2] == 0.0
    assert _mid("#3fa2f5") == render._BLUE["SPHERE_MID"]


def test_the_named_colours_are_unchanged():
    assert all(len(v) == 2 for v in render.TINTS.values())
    assert render.set_tint("薰衣草紫") == "薰衣草紫"
    assert render.set_tint("no such colour") == render.DEFAULT_TINT


def test_message_fonts_follow_the_chosen_text_size():
    assert orb_app._mf(10) == ("Microsoft JhengHei", 10)
    assert orb_app.set_text_size(4) == 4
    assert orb_app._mf(10, "bold") == ("Microsoft JhengHei", 14, "bold")
    assert orb_app.set_text_size("nonsense") == 0 and orb_app.set_text_size(99) == 0
    assert [points for _name, points in orb_app.TEXT_SIZES][0] == 0


def _panel(x, y, w, h, orb=(900, 600, 96)):
    moved = []
    return SimpleNamespace(orb=SimpleNamespace(_x=orb[0], _y=orb[1], _size=orb[2]),
                           winfo_x=lambda: x, winfo_y=lambda: y, winfo_width=lambda: w,
                           winfo_height=lambda: h, place_near_orb=lambda: moved.append(1)), moved


def test_a_panel_enlarged_over_the_ball_goes_back_beside_it():
    panel, moved = _panel(500, 100, 480, 620)            # grew to the right and down, over the ball
    orb_app.ChatPanel._clear_of_the_orb(panel)
    assert moved == [1]


def test_a_panel_that_is_not_over_the_ball_stays_where_it_was_put():
    panel, moved = _panel(500, 100, 380, 480)
    orb_app.ChatPanel._clear_of_the_orb(panel)
    assert moved == []


def test_an_enlarged_panel_finds_a_spot_that_clears_the_ball():
    x, y = orb_app._panel_spot((900, 600, 96), (0, 0, 1920, 1040), 520, 640)
    assert x + 520 <= 900 or x >= 996 or y + 640 <= 600 or y >= 696


def test_a_colour_changed_while_the_rest_loop_is_drawn_does_not_end_the_drawing():
    """Live, 2026-11-11: a second colour picked within seconds of the first. The
    background renderer was made for the first colour's plates and looked the new
    colour up in them - KeyError, and its thread ended with a traceback."""
    render.set_tint("珊瑚紅")
    hud = render.LiveOrb(96, 1)
    hud.frame(render.Pose())
    render.set_tint("#101010")
    frame = hud.frame(render.Pose())
    assert frame.size == (96, 96)
