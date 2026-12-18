"""Animated info cards (HTML / CSS through 小言's own Chromium) land in a real film and move.

auto-edit-workspace review (2026-11-10, the owner chose it): its cards are HTML animations
rendered to video. 小言 renders them with the Chromium it already ships, captures the
opening with transparency, and the editor shows the frames as a sticker.
"""

from __future__ import annotations

import av
import numpy as np
import pytest

from app import paths
from app.agent import executor
from app.media import html_cards
from app.tools import manifest
from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")


def _frames_at(path, seconds):
    out = {}
    with av.open(str(path)) as box:
        stream = box.streams.video[0]
        for frame in box.decode(stream):
            t = float(frame.pts * stream.time_base)
            for s in seconds:
                if s not in out and t >= s:
                    out[s] = frame.to_ndarray(format="rgb24")
            if len(out) == len(seconds):
                break
    return out


def test_cards_render_with_transparency(tmp_path):
    frames = html_cards.render("stat", {"value": 1380, "unit": "萬", "label": "開價"}, tmp_path, accent="#FFB703")
    assert frames and len(frames) == int(html_cards.ANIM_SECONDS * html_cards.FPS)
    from PIL import Image

    first, last = Image.open(frames[0]), Image.open(frames[-1])
    assert first.mode == "RGBA" and first.size == last.size
    alpha = np.asarray(last)[..., 3]
    assert alpha[0, 0] == 0 and alpha.max() > 200            # clear around, solid card
    assert not np.array_equal(np.asarray(first), np.asarray(last))   # it moves


def test_cards_appear_in_the_film_and_animate():
    folder = paths.UPLOADS_PATH / "video_cards"
    folder.mkdir(parents=True, exist_ok=True)
    clip = _clip(folder / "plain.mp4", 9, (40, 120, 70))
    r = executor.run_tool("video_edit", {
        "clips": [{"path": str(clip)}], "aspect": "9:16", "edit_style": "clean", "auto_captions": False,
        "name": "資訊卡測試",
        "storyboard": [
            {"kind": "steps", "start": 1.0, "title": "三步驟", "items": ["打開設定", "選雲端備份", "立即備份"]},
            {"kind": "stat", "start": 5.5, "value": 1380, "unit": "萬", "label": "開價"}]}, confirmed=False)
    assert r.success, r.summary
    out = r.data["path"]
    shots = _frames_at(out, [0.5, 1.15, 2.5, 5.6, 6.6])
    plain = shots[0.5].astype(int)
    for t in (1.15, 2.5, 5.6, 6.6):
        assert np.abs(shots[t].astype(int) - plain).mean() > 4, t      # a card is on screen
    assert np.abs(shots[2.5].astype(int) - shots[1.15].astype(int)).mean() > 1   # the steps arrived in turn
    assert np.abs(shots[6.6].astype(int) - shots[5.6].astype(int)).mean() > 0.5  # the number counted up
    manifest.record([{"tool_name": "video_edit", "test_name": "test_cards_appear_in_the_film_and_animate",
                      "passed": True}])
