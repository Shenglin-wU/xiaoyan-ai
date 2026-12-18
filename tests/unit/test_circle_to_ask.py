"""圈選問: a closed drag of the orb takes a screen area; an ordinary move does not."""
from __future__ import annotations

import math

from app.orb import region_capture as rc


def _circle(cx, cy, r, n=40, turns=1.0):
    return [(cx + r * math.cos(turns * math.tau * i / n), cy + r * math.sin(turns * math.tau * i / n))
            for i in range(n + 1)]


def test_going_around_something_is_a_loop():
    assert rc.is_closed_loop(_circle(500, 400, 120))


def test_moving_the_orb_is_not():
    line = [(100 + 10 * i, 300) for i in range(60)]
    assert not rc.is_closed_loop(line)


def test_a_back_and_forth_scribble_encloses_nothing():
    scribble = [(100 + (i % 2) * 300, 300 + i) for i in range(40)]
    assert not rc.is_closed_loop(scribble)


def test_a_small_wiggle_is_not_a_selection():
    assert not rc.is_closed_loop(_circle(500, 400, 20))


def test_an_open_arc_is_not_a_loop():
    assert not rc.is_closed_loop(_circle(500, 400, 150, turns=0.5))


def test_crop_maps_logical_to_physical_pixels():
    # 150% scaling: a 1280x720 logical desktop grabbed as 1920x1080
    box = rc.crop_box((100, 100, 300, 200), (0, 0, 1280, 720), (1920, 1080))
    assert box == (150, 150, 450, 300)


def test_crop_follows_a_monitor_left_of_the_primary():
    box = rc.crop_box((-500, 10, -300, 110), (-1920, 0, 3840, 1080), (3840, 1080))
    assert box == (1420, 10, 1620, 110)


def test_crop_is_clamped_and_tiny_boxes_are_refused():
    assert rc.crop_box((1270, 700, 1400, 900), (0, 0, 1280, 720), (1280, 720)) is None
    assert rc.crop_box((5, 5, 10, 10), (0, 0, 1280, 720), (1280, 720)) is None


def test_the_question_carries_the_image_path():
    import pathlib

    src = pathlib.Path("app/orb/app.py").read_text(encoding="utf-8")
    assert "text + note" in src.split("def _send_text")[1][:1500]
    assert src.count("self.panel.take_attachment_note()") == 1
    assert "圈選畫面提問" in src
