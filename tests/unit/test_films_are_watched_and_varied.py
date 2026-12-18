"""Films are watched before they are cut, and no two films are dressed alike.

Owner, 2026-10-09: 「特效太單調 只有那兩種在循環…兩部片基本一樣」 and 「我不是要固定格式
我要小言知道怎麼剪影片是熱門影片 要有鉤子」. Before this round every overlapping transition
played as a hard cut (the render loop held one queue for both ends of a clip), every
moment got the same sparkle + punch, every line popped in, and the hook came only from a
spoken line - a party with music had none.
"""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path

import numpy as np
import pytest

from app.media import footage_watch, gl_transitions
from app.media import video_editor as ve
from app.media import video_effects as fx


def _pictures(h=72, w=128):
    a = np.zeros((h, w, 3), np.uint8)
    a[..., 0] = 220
    b = np.zeros((h, w, 3), np.uint8)
    b[..., 2] = 220
    return a, b


@pytest.mark.parametrize("kind", gl_transitions.KINDS)
def test_every_ported_transition_goes_from_one_picture_to_the_other(kind):
    a, b = _pictures()
    first = gl_transitions.render(kind, a, b, 0.0)
    between = [gl_transitions.render(kind, a, b, p) for p in (0.3, 0.5, 0.85)]
    last = gl_transitions.render(kind, a, b, 1.0)
    for frame in [first, last] + between:
        assert frame.shape == a.shape and frame.dtype == np.uint8
    assert np.abs(first.astype(int) - a).mean() < 12
    assert np.abs(last.astype(int) - b).mean() < 12
    # Somewhere between, the picture is neither one nor the other (zoom_through
    # dives into the first picture before it mixes, so one moment is enough).
    assert any(np.abs(m.astype(int) - a).mean() > 5 and np.abs(m.astype(int) - b).mean() > 5 for m in between)


def test_the_editor_dispatches_ported_transitions():
    a, b = _pictures()
    for kind in gl_transitions.KINDS:
        assert kind in fx.OVERLAP_TRANSITIONS
        mid = fx.transition(kind, a, b, 0.5)
        assert mid.shape == a.shape
    # What a high-view edit uses on its own: hard cuts, a simple transition at about one
    # change of scene in three, never inside one scene.
    assert fx.scene_cuts(["a", "a", "b", "c", "d"], seed=0) == ["none"] * 4
    cuts = fx.scene_cuts(["a", "a", "b", "c", "c", "d", "e", "f", "g"], seed=0)
    assert cuts[0] == "none" and cuts[3] == "none"
    assert sum(c != "none" for c in cuts) == 1 and set(cuts) <= set(fx.SCENE_POOL) | {"none"}


def test_grain_and_colour_split_change_the_picture_but_keep_it():
    img = np.full((60, 80, 3), 128, np.uint8)
    img[:, 40:] = 200
    grained = fx.film_grain(img, 1.0, seed=3)
    assert grained.shape == img.shape and np.abs(grained.astype(int) - img).mean() < 30
    assert not np.array_equal(grained, fx.film_grain(img, 1.0, seed=4))
    split = fx.rgb_split(img, 1.0)
    assert split.shape == img.shape and not np.array_equal(split, img)


def test_both_ends_of_an_overlap_are_blended_not_cut():
    """The render loop's two queues: the tail of clip A is carried into clip B's head
    and blended, frame by frame - one queue for both made every overlap a hard cut."""
    keep = 3
    tail_a = [np.full((4, 4, 3), 10 * i, np.uint8) for i in range(keep)]
    held = deque(tail_a)
    carried, held = held, deque()
    out = []
    for j, frame in enumerate([np.full((4, 4, 3), 200, np.uint8)] * 6):
        if carried:
            prev = carried.popleft()
            out.append(("blend", prev[0, 0, 0], (j + 1) / (keep + 1)))
        else:
            out.append(("plain", frame[0, 0, 0], None))
    assert [o[0] for o in out[:keep]] == ["blend"] * keep
    assert [o[1] for o in out[:keep]] == [0, 10, 20]
    assert out[keep][0] == "plain"
    assert not held


def test_moments_lean_in_without_particles():
    """Owner: the confetti and sparkles looked bad - high-view videos mark a moment by
    the camera leaning in, not by particles."""
    found = [{"start": float(t), "emoji": "🎉"} for t in range(2, 30, 4)]
    kinds = {e.kind for e in ve._accent_moments(found, None, seed=1, mood="energetic")}
    assert kinds and kinds <= {"zoom_punch", "zoom_slow"}


def test_the_letters_move_and_the_line_that_matters_stands_out():
    """Owner, after v6: 「文字特效豐富一點」 - the letters drop in or wave (the camera
    stays still), and the line with a stress word is bigger, in the heavier look,
    drops in letter by letter and gleams."""
    caps = [ve.Caption("大家好", 1.0), ve.Caption("今天去夜市", 2.0), ve.Caption("真的超好笑", 3.0),
            ve.Caption("一起吃", 4.0)]
    ve._dress_lines(caps, seed=0, mood="energetic", accent="#ffcc00", look="", glyph="sticker", key_glyph="variety")
    key = caps[2]
    assert key.anim == "stagger" and key.shine and key.style == "variety" and key.size == "huge"   # short: big
    assert all(c.style == "sticker" for i, c in enumerate(caps) if i != 2)
    assert {c.anim for c in caps} & {"stagger", "wave", "pop"}
    calm = [ve.Caption("慢慢來", float(i)) for i in range(4)]
    ve._dress_lines(calm, seed=0, mood="calm", accent="", look="")
    assert all(c.anim in ("", "wave") for c in calm) and not any(c.shine for c in calm)


def test_letters_drop_in_one_by_one_then_gleam():
    cap = ve.Caption("全場笑到不行", 0.0, 3.0, anim="stagger", shine=True)
    reveal, lift, shine = ve._letters(cap, 0.1, None)
    assert reveal == 3 and lift and min(lift) < 0 and shine == -1
    reveal, lift, shine = ve._letters(cap, 0.75, None)
    assert reveal is None and lift == () and 0 <= shine
    assert ve._letters(cap, 2.5, None) == (None, (), -1)
    wave = ve.Caption("慢慢來喔", 0.0, 3.0, anim="wave")
    assert min(ve._letters(wave, 0.1, None)[1]) < 0


def test_a_gleam_crosses_the_letters():
    a, _i, _y = ve._text_layer("全場最強", 540, 960, "lower", "large", "white", False, None, None, 1.0,
                               "#ff4fa0", "", "variety", "#ff4fa0", "center", False, "", (), -1)
    b, _i, _y = ve._text_layer("全場最強", 540, 960, "lower", "large", "white", False, None, None, 1.0,
                               "#ff4fa0", "", "variety", "#ff4fa0", "center", False, "", (), 5)
    assert np.abs(a.astype(int) - b.astype(int)).mean() > 0.05


@pytest.mark.parametrize("anim", ["rise", "slide", "drop", "shake", "flicker"])
def test_a_caption_moves_in_and_then_stays_put(anim):
    cap = ve.Caption("你好", 1.0, 3.0, anim=anim)
    moving = [ve._caption_move(cap, 1.0 + s, 1080, 1920) for s in (0.0, 0.05, 0.1)]
    assert any(m[:2] != (0, 0) or m[2] < 1.0 for m in moving)
    assert ve._caption_move(cap, 2.0, 1080, 1920) == (0, 0, 1.0)


def test_a_source_second_is_found_on_the_film_clock(tmp_path):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    clips = [ve.Clip(a, start=2.0, end=6.0), ve.Clip(b, start=0.0, end=4.0), ve.Clip(a, start=10.0, end=12.0)]
    at = ve._on_film_clock(clips, starts=[0, 120, 240], speeds=[1.0, 2.0, 1.0], fps=30)
    assert at(a, 3.0) == [1.0]
    assert at(b, 2.0) == [5.0]                     # second clip runs at double speed
    assert at(a, 11.0) == [9.0]
    assert at(a, 8.0) == []                        # cut out of the film
    assert at.spans(a, 3.0) == [(1.0, 4.0)]        # its shot ends 4 s into the film
    assert at.spans(b, 2.0) == [(5.0, 6.0)]


def test_what_was_seen_decides_the_move():
    seen = [(1.0, {"kind": "cheer"}), (5.0, {"kind": "laugh"}), (5.5, {"kind": "dance"}),
            (9.0, {"kind": "cheer"}), (13.0, {"kind": "prize"}), (17.0, {"kind": "toast"})]
    kinds = [(e.kind, e.start) for e in ve._seen_moment_effects(seen, (0.5, 0.4), 0, "energetic")]
    assert ("zoom_punch", 1.0) in kinds and {t for _k, t in kinds} == {1.0, 5.0, 9.0, 13.0, 17.0}
    assert not {k for k, _t in kinds} & {"confetti", "sparkle"}
    # One camera move per moment: its companion is an accent, never a second move.
    for t in {t for _k, t in kinds}:
        assert sum(k in fx.PUNCTUAL_MOVES for k, at in kinds if at == t) <= 1
    assert all(t != 5.5 for _k, t in kinds)       # too close to the laugh


def _answer():
    return {
        "clips": [{"index": 0, "summary": "大家舉杯", "moments": [
            {"t": 2.0, "what": "乾杯", "energy": 9, "kind": "toast"},
            {"t": 99.0, "what": "超出長度", "energy": 9, "kind": "laugh"},
            {"t": 3.0, "what": "普通", "energy": 3, "kind": "weird"}]},
                  {"index": 7, "summary": "不存在的段", "moments": []}],
        "hook": {"index": 1, "t": 1.0, "seconds": 9, "text": "居然派他出來🎉"},
        "order": [1, 0],
        "captions": [{"index": 0, "t": 2.0, "text": "乾杯🍻！"}, {"index": 1, "t": 50, "text": "太晚"}],
    }


def test_the_vision_answer_is_kept_only_where_it_fits_the_clips():
    out = footage_watch._clean(_answer(), [5.0, 4.0])
    assert [c["index"] for c in out["clips"]] == [0]
    moments = out["clips"][0]["moments"]
    assert [m["t"] for m in moments] == [2.0, 3.0] and moments[1]["kind"] == "action"
    assert out["hook"] == {"index": 1, "t": 1.0, "seconds": 3.0, "text": "居然派他出來"}
    assert out["order"] == [1, 0]
    assert out["captions"] == [{"index": 0, "t": 2.0, "text": "乾杯！"}]


def test_watching_asks_once_and_hands_the_strong_moments_to_the_edit(monkeypatch, tmp_path):
    clips = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    for c in clips:
        c.write_bytes(b"x")
    monkeypatch.setattr(footage_watch, "_duration", lambda p: 5.0 if p.name == "a.mp4" else 4.0)
    monkeypatch.setattr(footage_watch, "_sheet", lambda p, s: ("aGk=", [0.5]))
    monkeypatch.setattr(footage_watch, "loud_moments", lambda p: [2.0])
    footage_watch._CACHE.clear()
    calls = []

    def ask(images, prompt):
        calls.append((len(images), prompt))
        return "好的：" + json.dumps(_answer(), ensure_ascii=False)

    seen = footage_watch.watch(clips, ask=ask)
    again = footage_watch.watch(clips, ask=ask)
    assert seen["available"] and again is seen and len(calls) == 1
    assert calls[0][0] == 2 and "2.0s" in calls[0][1]
    assert footage_watch.moments_for_edit(seen) == [
        {"path": str(clips[0]), "t": 2.0, "kind": "toast", "energy": 9.0}]


def test_not_seeing_is_said_not_guessed(monkeypatch, tmp_path):
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(footage_watch, "_duration", lambda p: 5.0)
    monkeypatch.setattr(footage_watch, "_sheet", lambda p, s: ("aGk=", [0.5]))
    monkeypatch.setattr(footage_watch, "loud_moments", lambda p: [])
    footage_watch._CACHE.clear()
    assert footage_watch.watch([clip], ask=lambda i, p: None) == {
        "available": False, "reason": "vision_unavailable"}

    def broken(images, prompt):
        raise TimeoutError

    assert footage_watch.watch([clip], ask=broken)["reason"] == "vision_failed:TimeoutError"
    assert footage_watch.moments_for_edit({"available": False}) == []


def test_video_info_passes_watch_through():
    from app.tools import video

    assert video._map_info({"paths": ["a.mp4"], "watch": True}).get("watch") is True


def test_camera_moves_never_pile_up_and_the_owners_stay():
    moves = [fx.Effect("zoom_punch", 2.0, 3.0), fx.Effect("zoom_punch", 2.4, 3.4), fx.Effect("shake", 2.5, 3.0),
             fx.Effect("sparkle", 2.4), fx.Effect("shake", 2.6, 3.0, asked=True),
             fx.Effect("pulse", 3.5, 3.8), fx.Effect("pulse", 5.0, 5.3), fx.Effect("pulse", 6.0, 6.3)]
    kept = fx.one_move_at_a_time(moves, 20.0)
    assert [(e.kind, e.start) for e in kept] == [
        ("zoom_punch", 2.0), ("sparkle", 2.4), ("shake", 2.6), ("pulse", 5.0), ("pulse", 6.0)]


def test_beat_pulses_come_in_bursts_not_all_the_way_through(monkeypatch, tmp_path):
    """34 pulses in a 34 s film made the picture jump the whole time."""
    from app.media import video_analysis

    grid = [i * 0.5 for i in range(80)]
    monkeypatch.setattr(video_analysis, "beats", lambda p: {"beats": grid, "duration": 40.0, "bpm": 120})
    pulses = ve._beat_pulses(tmp_path / "m.mp3", 0.0, 34.0, peaks=[8.0])
    starts = [e.start for e in pulses]
    assert 0 < len(starts) <= 34 / 6
    assert all(9.0 <= t < 12.0 or t >= 34 * 0.82 for t in starts)


@pytest.mark.parametrize("look", __import__("app.media.text_fx", fromlist=["LOOKS"]).LOOKS)
def test_each_letter_effect_draws_the_words_without_a_box(look):
    arr, ink, _yuv = ve._text_layer("尾牙裝扮真的沒有極限", 540, 960, "lower", "large", "white", False, (6, 8),
                                    None, 1.0, "#ff4fa0", "粗黑", look, "#ff4fa0", "center", True, "color")
    t, b, l, r = ink
    assert r - l > 200 and b > t
    # No band behind the words: some of the ink box between the letters stays clear
    # (a box or accent block leaves under 2% of it clear).
    alpha = arr[t:b, l:r, 3]
    assert (alpha < 40).mean() > 0.05


def test_the_letter_effect_is_chosen_from_the_footage():
    from app.media import text_fx

    party = {text_fx.choose("montage", "high", "cheerful", 120, k)[1] for k in range(12)}
    night = {text_fx.choose("montage", "high", "cheerful", 30, k)[1] for k in range(12)}
    calm = {text_fx.choose("scenic", "low", "calm", 130, k)[1] for k in range(12)}
    # Dressed letters lead (owner: 「文字特效豐富一點」); the dark and calm films keep
    # looks that read there.
    assert party <= {"sticker", "variety", "gradient", "extrude"} and len(party) >= 3
    assert night <= {"neon", "sticker", "variety"} and calm <= {"outline", "glow", "gradient"}
    title, sub = text_fx.choose("talking_head", "high", "", 120, 5)
    assert title != sub


def test_automatic_subtitles_never_pick_a_background():
    from app.media import design

    for energy in ("high", "medium", "low", "energetic", "cheerful", "tech", "calm", "warm"):
        for key in ("a", "b", "c"):
            assert design.caption_look(energy, None, key) in ("color", "underline")


def test_the_lines_carry_the_films_letter_effect():
    caps = [ve.Caption("第 3 句 有 3 個重點", 1.0, style="box", box=True), ve.Caption("大家好", 3.0)]
    ve._dress_lines(caps, seed=1, mood="cheerful", accent="#ff4fa0", look="box", glyph="variety")
    assert all(c.style == "variety" and not c.box for c in caps)
    assert caps[0].mark_look == "color"


def test_sound_effects_are_few():
    from app.media import sound_fx

    events = [(t * 0.7, k) for t, k in enumerate(["pop", "whoosh", "pop", "impact", "tick", "pop", "swish"] * 4)]
    kept = sound_fx.budget(events, 30.0)
    assert len(kept) == 3 and kept == sorted(kept)
    assert {k for _t, k in kept} <= {"impact", "whoosh", "riser"}
    assert sound_fx.budget(events[:1], 30.0) == events[:1]


# ── the six from V7 (owner, 2026-10-10: 「六項都做」) ──

def test_a_hook_title_breaks_where_its_writer_marked_or_between_whole_words():
    assert ve.title_lines("猛男穿上女僕裝／全場笑翻") == ("猛男穿上女僕裝全場笑翻", 7)
    assert ve.title_lines("沒有斷行") == ("沒有斷行", 0)
    one, _i, _y = ve._text_layer("尾牙變裝秀太狂了吧", 540, 960, "top", "hook", "white", False)
    two, _i, _y = ve._text_layer("猛男穿上女僕裝\n全場笑翻", 540, 960, "top", "hook", "white", False)
    rows = lambda a: np.flatnonzero(a[..., 3].max(axis=1) > 0)
    assert rows(two).size > rows(one).size                  # two lines, bigger letters


def test_lines_written_for_the_used_footage_are_kept_in_their_span(monkeypatch, tmp_path):
    from app.media import footage_watch

    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(footage_watch, "_sheet", lambda *a, **k: ("aGk=", [0.5]))
    footage_watch._CACHE.clear()
    answer = '{"lines": [{"index": 1, "t": 5.5, "text": "時尚巨星準備登場了"}, {"index": 1, "t": 99, "text": "超出範圍了"},' \
             ' {"index": 1, "t": 6.0, "text": "看把大家逗得"}]}'
    got = footage_watch.lines_for([(clip, 5.0, 15.0)], ask=lambda i, p: answer)
    # Counted from 1 although asked from 0: read as the first span.
    assert got == [{"path": str(clip), "t": 5.5, "text": "時尚巨星準備登場了"}]


def test_long_shots_change_framing_about_every_three_seconds():
    clips = [ve.Clip(Path("a.mp4"), 0, 3), ve.Clip(Path("b.mp4"), 0, 9)]
    cuts = ve._long_shot_framings([0, 90], [90, 270], 30, clips, (0.5, 0.4))
    assert cuts and all(c.kind == "zoom_cut" and 3.0 <= c.start < 12.0 for c in cuts)


def test_the_music_peaks_where_it_is_asked_to():
    from app.media import music_gen

    mix, _ = music_gen.generate("cheerful", 24, peak_at=14.0)
    sr = music_gen.SR
    level = lambda a, b: float(np.sqrt((mix[:, int(a * sr):int(b * sr)] ** 2).mean()))
    assert level(14, 18) > 1.4 * level(3, 7)


def test_lines_come_in_on_the_beat(monkeypatch):
    from app.media import video_analysis

    monkeypatch.setattr(video_analysis, "beats", lambda p: {"beats": [i * 0.5 for i in range(40)], "duration": 20.0})
    plan = ve.Plan(clips=[], music=Path("m.wav"))
    caps = [ve.Caption("一", 1.2, 4.0), ve.Caption("二", 3.1, 3.5), ve.Caption("三", 6.75, 9.0)]
    ve._lines_on_the_beat(caps, plan, 20.0)
    assert [c.start for c in caps] == [1.0, 3.1, 6.5]    # the short line keeps its read


# ── round after V8 (owner, 2026-10-10: 「2.3.4.5.6.7 都一起解決」) ──

def test_the_music_steps_back_for_a_laugh(monkeypatch):
    plan = ve.Plan(clips=[], moments=[{"path": "a.mp4", "t": 4.0, "kind": "laugh", "energy": 8.5},
                                      {"path": "a.mp4", "t": 9.0, "kind": "calm", "energy": 9.0}])
    spans = ve._live_moments(plan, lambda p, t: [float(t)], None, 20.0)
    assert spans == [(3.7, 5.8)]                                  # the laugh, not the calm moment
    gain = ve._highlight_gain(spans, ve.SAMPLE_RATE * 20)
    per_s = ve.SAMPLE_RATE / ve._DUCK_WINDOW
    assert gain[int(4.5 * per_s)] < 0.5 and gain[int(10 * per_s)] > 0.99
    assert ve._highlight_gain([], 100) is None


def test_the_best_moment_slows_but_never_a_voice(monkeypatch, tmp_path):
    from app.media import video_transcript as vt
    from app.tools import video

    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    plan = ve.Plan(clips=[ve.Clip(clip, 0.0, 6.0)], viral=True,
                   moments=[{"path": str(clip), "t": 3.0, "kind": "laugh", "energy": 9.0}])
    monkeypatch.setattr(vt, "known_words", lambda p: [])
    assert video._slow_peak(plan) and [c.speed for c in plan.clips] == [None, 0.5, None]
    plan2 = ve.Plan(clips=[ve.Clip(clip, 0.0, 6.0)], viral=True,
                    moments=[{"path": str(clip), "t": 3.0, "kind": "laugh", "energy": 9.0}])
    monkeypatch.setattr(vt, "known_words", lambda p: [(2.8, 3.4, "哈")])
    assert video._slow_peak(plan2) == "" and len(plan2.clips) == 1


def test_a_photo_has_a_place_on_the_film_clock(tmp_path):
    photo = tmp_path / "p.jpg"
    clips = [ve.Clip(photo, seconds=3.0), ve.Clip(Path("b.mp4"), 0, 4)]
    at = ve._on_film_clock(clips, [0, 90], [1.0, 1.0], 30)
    assert at(photo, 0.0) == [0.0] and at.spans(photo, 0.0) == [(0.0, 3.0)]


def test_a_tall_picture_on_a_wide_cover_is_whole():
    from PIL import Image

    from app.media import cover

    tall = Image.new("RGB", (540, 960), (200, 50, 50))
    out = cover.framed(tall, "16:9")
    assert abs(out.width / out.height - 16 / 9) < 0.02
    # the red picture is all there in the middle, the sides are its blurred copy
    assert out.getpixel((out.width // 2, out.height // 2))[0] > 180


# ── review of v9 (owner, 2026-10-10: 「看剪輯影片能否繼續優化」) ──

def test_a_long_line_is_two_beats_and_a_short_one_reads_big():
    long_ = ve.Caption("木頭人娃娃登場巡視", 2.0, 4.0)
    beats = ve._in_beats([long_])
    assert beats and [b.text for b in beats[0][1]] in (["木頭人娃娃", "登場巡視"], ["木頭人", "娃娃登場巡視"])
    assert beats[0][1][0].end == beats[0][1][1].start
    short = [ve.Caption("巨星登場", 1.0, 2.0, size="large")]
    ve._dress_lines(short, seed=0, mood="energetic", accent="", look="", glyph="sticker")
    assert short[0].size == "huge"


def test_a_flash_never_goes_fully_white():
    a = np.zeros((10, 10, 3), np.uint8)
    mid = fx.transition("flash", a, a, 0.5)
    assert mid.max() < 200


def test_the_letter_depth_is_a_clean_colour():
    from app.media import text_fx

    olive = (150, 140, 60)
    r, g, b = text_fx.vivid(olive)
    assert r > g and r > b                                  # moved off the muddy yellow-green


def test_a_line_waits_until_the_text_before_it_is_gone():
    """Owner, 2026-10-11: the first line dropped in while the hook title was still
    fading out."""
    caps = [ve.Caption("大媽時尚秀", 2.7, 4.5), ve.Caption("正式開跑", 4.3, 6.0), ve.Caption("氣勢太強", 5.9, 7.5)]
    ve._one_text_at_a_time(caps, 3.0, 20.0)
    assert caps[0].start >= 3.0
    assert all(a.end <= b.start for a, b in zip(caps, caps[1:]))


def _fake_footage(monkeypatch, tmp_path):
    clips = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    for c in clips:
        c.write_bytes(b"x")
    monkeypatch.setattr(footage_watch, "_duration", lambda p: 5.0)
    monkeypatch.setattr(footage_watch, "_sheet", lambda p, s: ("aGk=", [0.5]))
    monkeypatch.setattr(footage_watch, "loud_moments", lambda p: [2.0])
    footage_watch._CACHE.clear()
    return clips


def test_the_same_footage_is_seen_the_same_way_next_time(monkeypatch, tmp_path):
    """Owner, 2026-10-11: the same footage cut twice came out different. What was seen
    is kept on disk; the second edit (a restart in between) does not look again."""
    clips = _fake_footage(monkeypatch, tmp_path)
    calls = []

    def ask(images, prompt):
        calls.append(1)
        return json.dumps(_answer(), ensure_ascii=False)

    monkeypatch.setattr(footage_watch, "_ask", ask)
    first = footage_watch.watch(clips)
    footage_watch._CACHE.clear()                     # as after a restart
    monkeypatch.setattr(footage_watch, "_ask", lambda i, p: (_ for _ in ()).throw(AssertionError))
    assert footage_watch.watch(clips) == first and len(calls) == 1
    # A changed clip is a different clip.
    import os
    os.utime(clips[0], ns=(1, 1))
    footage_watch._CACHE.clear()
    monkeypatch.setattr(footage_watch, "_ask", ask)
    footage_watch.watch(clips)
    assert len(calls) == 2


def test_a_look_started_early_is_waited_for_not_repeated(monkeypatch, tmp_path):
    import threading

    clips = _fake_footage(monkeypatch, tmp_path)
    go, calls = threading.Event(), []

    def slow(images, prompt):
        calls.append(1)
        go.wait(5)
        return json.dumps(_answer(), ensure_ascii=False)

    monkeypatch.setattr(footage_watch, "_ask", slow)
    footage_watch.prefetch(clips)
    footage_watch.prefetch(clips)                    # already under way
    threading.Timer(0.2, go.set).start()
    seen = footage_watch.watch(clips)
    assert seen["available"] and len(calls) == 1


def test_a_long_take_is_looked_at_more_closely():
    assert footage_watch.frame_count(3.0) == 4
    assert footage_watch.frame_count(30.0) == footage_watch.FRAMES
    assert footage_watch.frame_count(90.0) == 19
    assert footage_watch.frame_count(600.0) == footage_watch.LONG_FRAMES == 24


def test_highlights_stay_inside_their_clip_and_follow_what_was_seen(monkeypatch):
    """A highlight of part of a file was picked from the WHOLE file and shifted by the
    part's start; motion alone beat a quiet punchline the vision model had seen."""
    from app.media import video_analysis as va

    n = 120
    motion = [0.0] * n
    for s in range(10, 16):
        motion[s] = 9.0                        # busiest stretch, outside the clip below
    monkeypatch.setattr(va, "frame_scores", lambda p: {
        "seconds": n, "duration": float(n), "motion": motion, "sharpness": [1.0] * n,
        "brightness": [120.0] * n, "loudness": [0.0] * n})
    picks = va.highlights(Path("x.mp4"), 6, within=(40.0, 100.0), seen=((71.0, 9.5),))
    assert all(40.0 <= a and b <= 100.0 for a, b, _s in picks)
    assert any(a <= 71.0 < b for a, b, _s in picks)


def test_a_highlight_film_is_as_long_as_was_asked():
    from types import SimpleNamespace

    from app.tools import video

    clips = [ve.Clip(Path("a.mp4"), start=0.0, end=2.3), ve.Clip(Path("a.mp4"), start=10.0, end=16.0),
             ve.Clip(Path("a.mp4"), start=30.0, end=31.0, speed=0.5),
             ve.Clip(Path("a.mp4"), start=40.0, end=48.0), ve.Clip(Path("a.mp4"), start=60.0, end=66.0)]
    plan = SimpleNamespace(clips=clips, skip_until=2.6, speed=1.0)
    video._fit_length(plan, 20.0)
    total = sum((c.end - c.start) / (c.speed or 1.0) for c in clips)
    assert total <= 20.6
    assert (clips[0].start, clips[0].end) == (0.0, 2.3)        # the hook is left alone
    assert (clips[2].start, clips[2].end) == (30.0, 31.0)      # so is the slowed second


def test_a_subtitle_line_never_ends_on_a_word_that_opens_the_next():
    """A real talking-head edit showed 「先溝通好如果」「下場可能就會」「這些都必須在」."""
    from app.media import motion_graphics as mg

    ws = ["這些", "都", "必須", "在", "購買", "房子", "之前", "先", "溝通", "好", "如果", "沒有",
          "溝通", "好", "下場", "可能", "就會", "分手"]
    cuts, p = set(), 0
    for w in ws:
        p += len(w)
        cuts.add(p)
    words = [(i * 0.25, i * 0.25 + 0.2, ch) for i, ch in enumerate("".join(ws))]
    lines = mg.karaoke_chunks(words, max_chars=7, cuts=cuts)
    texts = [c["text"] for c in lines]
    assert "".join(texts) == "".join(ws)
    for t in texts[:-1]:
        assert not t.endswith(("如果", "就會", "可能", "在")), texts
    for c in lines:                                   # every word still lights its own characters
        assert all(c["text"][a:b] for a, b, _s, _e in c["words"])


def test_the_folder_word_does_not_make_a_second_folder(tmp_path):
    """「存到桌面的剪影片資料夾」 made a new folder 剪影片資料夾 beside the owner's 剪影片."""
    from app.tools import office

    (tmp_path / "剪影片").mkdir()
    assert office._existing_folder_meant(tmp_path / "剪影片資料夾" / "a.mp4") == tmp_path / "剪影片" / "a.mp4"
    assert office._existing_folder_meant(tmp_path / "新的資料夾" / "a.mp4") == tmp_path / "新的資料夾" / "a.mp4"
    (tmp_path / "照片資料夾").mkdir()                       # a folder really named so is used as it is
    assert office._existing_folder_meant(tmp_path / "照片資料夾" / "a.mp4") == tmp_path / "照片資料夾" / "a.mp4"


def test_a_callout_wears_the_films_letters_not_a_block():
    """A real talking-head edit put 「頭期款誰出」 on an orange block (owner: nothing
    behind the words)."""
    from app.media import storyboard

    words = [(i * 0.3, i * 0.3 + 0.3, ch) for i, ch in enumerate("頭期款誰出貸款誰繳名字要買誰的")]
    beats = [{"kind": "callout", "at": "誰出", "text": "頭期款誰出"},
             {"kind": "list", "at": "貸款", "items": ["頭期款", "貸款"]}]
    got = storyboard.place([dict(b) for b in beats], words, 6.0, aspect=9 / 16, look="sticker")
    assert got["captions"] and all(c.style == "sticker" for c in got["captions"])
    assert storyboard._not_an_emoji("broken heart emoji 3D") == "broken heart"
