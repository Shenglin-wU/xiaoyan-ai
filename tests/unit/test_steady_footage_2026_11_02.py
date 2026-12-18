"""Ordinary footage does not zoom in and out either (owner, 2026-11-02: 「做影片 畫面一直跳?
不管是轉場還是正常畫面她會一直畫面放大放小 怪怪的」).

What did it: a long shot went wide / closer / wide every 2.7 s (zoom_cut framings), moments
pushed in and eased out, a slow push-in filled every 3 s without a change and snapped back
where it ended, and a film made from pictures pushed in on one shot and pulled out on the next.
"""

from __future__ import annotations

from app.media import design
from app.media import edit_review
from app.media import video_editor as ve
from app.media import video_effects as fx


def test_a_steady_film_never_pulls_out_after_pushing_in():
    for key in ("a", "b", "買房", "尾牙"):
        moves = design.motions_for(8, key, steady=True)
        assert "out" not in moves
        assert all(x != y for x, y in zip(moves, moves[1:]))
    assert "out" in design.motions_for(4, "a")          # the owner asked for moves: all four


def test_moving_words_bring_the_moves_back():
    assert design.owner_asked_for_motion("鏡頭慢慢推近")
    assert design.owner_asked_for_motion("加一點運鏡")
    assert not design.owner_asked_for_motion("畫面一直放大縮小，不要跳動")


def test_a_steady_film_gets_no_push_ins_for_quiet_stretches():
    plan = ve.Plan(clips=[], steady=True)
    found = edit_review.plan_review(plan, [], [6.0], 12.0, (1080, 1920))
    assert not found["filled"]
    assert not [e for e in plan.effects if e.kind == "zoom_slow"]
    loose = ve.Plan(clips=[])
    assert edit_review.plan_review(loose, [], [6.0], 12.0, (1080, 1920))["filled"]


def test_a_short_photo_shot_moves_less(tmp_path):
    import numpy as np
    from PIL import Image

    pic = tmp_path / "p.png"
    Image.fromarray((np.indices((400, 600)).sum(axis=0) % 255).astype("uint8")).convert("RGB").save(pic)
    plan = ve.Plan(clips=[], fit="crop")

    def zoom_over(seconds):
        frames = list(ve._photo_frames(ve.Clip(pic, seconds=seconds, motion="in"), int(seconds * 30), 30,
                                       (320, 240), plan))
        first = frames[0].to_ndarray(format="gray").astype(float)
        last = frames[-1].to_ndarray(format="gray").astype(float)
        return float(np.abs(first - last).mean())

    assert zoom_over(2.0) < zoom_over(4.0)


def test_a_photo_and_a_film_of_any_height_render_in_their_own_colours(tmp_path):
    # A height of 4n+2 (the picture shrunk, or the film itself) put the chroma planes off
    # OpenCV's rows: reshape failed and the whole film with it (since 0.1.79).
    import numpy as np
    from PIL import Image

    plan = ve.Plan(clips=[], fit="crop")
    for pic_size, film in (((602, 282), (322, 242)), ((600, 400), (320, 240)), ((5000, 3002), (1080, 1350))):
        pic = tmp_path / f"p{pic_size[1]}.png"
        Image.new("RGB", pic_size, (200, 30, 40)).save(pic)
        frames = list(ve._photo_frames(ve.Clip(pic, seconds=1.0, motion="in"), 6, 30, film, plan))
        rgb = frames[-1].to_ndarray(format="rgb24").astype(int)
        assert rgb.shape[:2] == (film[1], film[0])
        assert np.abs(rgb[film[1] // 2, film[0] // 2] - [200, 30, 40]).max() < 12
        assert np.abs(rgb[-2, -2] - [200, 30, 40]).max() < 12


def test_not_saving_a_capcut_project_is_a_no():
    from app.agent import editor_project_ask as ask

    assert ask.owner_choice("剪成30秒精華，不用存CapCut專案") is False      # read as a yes before
    assert ask.owner_choice("不用存 CapCut 專案") is False
    assert ask.owner_choice("不要字幕，要剪映專案") is True
    assert ask.owner_choice("要存一份剪映草稿") is True
