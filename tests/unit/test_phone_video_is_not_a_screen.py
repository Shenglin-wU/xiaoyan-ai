"""Handheld phone video is not a screen recording.

Compression and noise reduction made all six of the owner's house clips look like a
screen (equal neighbouring pixels, sharp wood grain), so they were zoomed 「where the
screen changes」. A screen also sits still between moments; a hand-held camera does
not. Measured: screen recording 0.94-1.0 of the frame unchanged a second later,
handheld phone clips 0.03-0.58.
"""

from __future__ import annotations

from PIL import Image

from app.media import footage_read as fr


def _flat():
    return Image.new("RGB", (64, 36), (240, 240, 240))


def test_a_screen_look_that_moves_is_camera_footage(monkeypatch):
    monkeypatch.setattr(fr, "screen_like", lambda im: True)
    monkeypatch.setattr(fr, "stillness", lambda path, pairs=4: 0.13)
    assert not fr.is_screen_recording("phone.mp4", stills=[_flat()] * 3)


def test_a_screen_look_that_sits_still_is_a_screen(monkeypatch):
    monkeypatch.setattr(fr, "screen_like", lambda im: True)
    monkeypatch.setattr(fr, "stillness", lambda path, pairs=4: 0.96)
    assert fr.is_screen_recording("app.mp4", stills=[_flat()] * 3)


def test_a_still_camera_shot_is_not_a_screen(monkeypatch):
    monkeypatch.setattr(fr, "screen_like", lambda im: False)
    monkeypatch.setattr(fr, "stillness", lambda path, pairs=4: 1.0)
    assert not fr.is_screen_recording("tripod.mp4", stills=[_flat()] * 3)


def test_the_threshold_sits_between_what_was_measured():
    assert 0.58 < fr.SCREEN_STILLNESS < 0.94
