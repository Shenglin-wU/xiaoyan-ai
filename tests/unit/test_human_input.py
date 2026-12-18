"""Input is not disguised as a person (owner, M9-B, 2026-11-16).

Typing and mouse movement used to imitate a human (random key gaps, a curved, jittered
pointer path, random press times) to lower the chance of bot detection. That is gone:
typing has an optional FIXED pace, the pointer goes straight to its point, a drag moves
in fixed straight-line steps (what a drag needs to register). Pure logic - no real input.
"""

from __future__ import annotations

import inspect

from app.desktop.drivers import keyboard, mouse


def test_nothing_human_is_left_in_the_drivers():
    for module in (keyboard, mouse):
        source = inspect.getsource(module)
        assert "import random" not in source and "random." not in source, module.__name__
        assert "_human" not in source
    assert "human" not in inspect.signature(keyboard.send_text).parameters
    for fn in (mouse.move, mouse.click, mouse.right_click, mouse.double_click, mouse.scroll, mouse.drag):
        assert "human" not in inspect.signature(fn).parameters, fn.__name__


def test_a_drag_moves_in_even_straight_steps_and_lands_exactly():
    pts = mouse.line_points(0, 0, 200, 100, steps=10)
    assert len(pts) == 10 and pts[-1] == (200, 100)
    xs = [p[0] for p in pts]
    gaps = {b - a for a, b in zip([0] + xs, xs)}
    assert gaps == {20}                                  # evenly spaced, nothing random
    assert mouse.line_points(0, 0, 200, 100, steps=10) == pts   # the same every time


def test_a_short_drag_still_ends_on_the_target():
    assert mouse.line_points(10, 10, 12, 11, steps=3)[-1] == (12, 11)
