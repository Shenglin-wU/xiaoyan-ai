"""A photo given N seconds is on screen N seconds, transitions or not.

Stability check of 0.1.81 (2026-11-03): 「用…桃園園朗資料夾裡的照片做一支 30 秒的房屋介紹」 -
the model gave ten photos 3 s each with crossfades and captions on a 0-30 s clock; the
film came out 24.6 s and the captions slid onto the wrong rooms (「氣派大器門面」 over a
bedroom), because each crossfade took its 0.6 s out of the film's length."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from app.media import video_editor as ve


def _photos(tmp_path: Path, n: int) -> list[Path]:
    out = []
    for k in range(n):
        p = tmp_path / f"{k}.jpg"
        Image.fromarray(np.full((240, 320, 3), 40 * k, np.uint8)).save(p)
        out.append(p)
    return out


def test_each_photo_grows_by_half_of_each_overlap_it_shares(tmp_path):
    clips = [ve.Clip(p, seconds=3) for p in _photos(tmp_path, 3)]
    got = ve.photo_lengths_with_laps(clips, [3.0, 3.0, 3.0], "crossfade", 0.6)
    assert [round(x, 6) for x in got] == [3.3, 3.6, 3.3]
    assert ve.photo_lengths_with_laps(clips, [3.0, 3.0, 3.0], "none", 0.6) == [3.0, 3.0, 3.0]


def test_a_crossfaded_photo_film_runs_the_seconds_asked(tmp_path):
    clips = [ve.Clip(p, seconds=2, motion="none") for p in _photos(tmp_path, 4)]
    plan = ve.Plan(clips=clips, transition="crossfade", transition_seconds=0.6,
                   photos_hold_their_seconds=True, photo_motion=False)
    made = ve.edit(plan, tmp_path / "out.mp4")
    assert abs(float(made["seconds"]) - 8.0) < 0.15, made["seconds"]
