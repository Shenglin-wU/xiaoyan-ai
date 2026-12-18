"""「我要小言剪的就是那種影片：有動畫、有插圖、有效果、有轉場，不是簡單的特效來敷衍」:
the pieces of a high-view short video - sound on motion, pictures on what is said,
a layout that never stacks two things in one place, word-box subtitles, zoom cuts."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw

from app.media import sound_fx, storyboard
from app.media import video_editor as ve
from app.media import video_effects as fx


def test_every_sound_effect_is_made_here_and_never_clips():
    for kind in sound_fx.KINDS:
        x = sound_fx.make(kind, seed=7)
        assert x.shape[0] == 2 and x.shape[1] > 100, kind
        assert float(np.abs(x).max()) <= 0.95, kind
    whoosh = sound_fx.make("whoosh", seed=1)[0]
    third = len(whoosh) // 3

    def centroid(seg):
        spec = np.abs(np.fft.rfft(seg))
        freqs = np.fft.rfftfreq(len(seg), 1 / sound_fx.RATE)
        return float((spec * freqs).sum() / spec.sum())

    assert centroid(whoosh[-third:]) > centroid(whoosh[:third])      # it sweeps upward
    assert not np.array_equal(sound_fx.make("pop", seed=1), sound_fx.make("pop", seed=2))   # never identical


def test_sounds_too_close_together_collapse_and_land_in_the_track():
    events = sound_fx.spaced([(1.0, "pop"), (1.1, "pop"), (2.0, "ding")])
    assert events == [(1.0, "pop"), (2.0, "ding")]
    track = np.zeros((2, sound_fx.RATE * 3), dtype=np.float32)
    assert sound_fx.mix_into(track, track.shape[1], events) == 2
    assert np.abs(track[:, int(1.0 * sound_fx.RATE):int(1.1 * sound_fx.RATE)]).max() > 0.1


def test_beats_are_anchored_on_what_is_said():
    words = [(0.0, 0.3, "電腦"), (0.3, 0.6, "就會"), (0.6, 0.9, "快"), (0.9, 1.2, "三倍")]
    assert storyboard.time_of("快三倍", words) == 0.6
    assert storyboard.time_of("就會快很多很多", words) == 0.3        # a paraphrased tail still finds its start
    assert storyboard.time_of("不存在的話", words) is None


def _sketch(bg=(217, 217, 217)) -> bytes:
    img = Image.new("RGB", (400, 400), bg)
    ImageDraw.Draw(img).ellipse((120, 120, 280, 280), fill=(230, 60, 40))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_a_drawing_becomes_a_sticker_with_a_white_rim(tmp_path):
    out = storyboard.cut_out(_sketch(), tmp_path / "s.png")
    a = np.asarray(Image.open(out))
    assert a[0, 0, 3] == 0                                           # background gone
    cy, cx = a.shape[0] // 2, a.shape[1] // 2
    assert a[cy, cx, 3] == 255 and a[cy, cx, 0] > 200                 # the subject kept
    rim = a[cy, :, :][a[cy, :, 3] == 255]
    assert (rim[:, :3] > 240).all(axis=1).any()                       # a white rim around it
    plain = io.BytesIO()
    Image.fromarray(np.random.default_rng(0).integers(0, 255, (200, 200, 3), dtype=np.uint8)).save(plain, "PNG")
    assert storyboard.cut_out(plain.getvalue(), tmp_path / "n.png") is None   # no plain background: refused


def test_two_beats_never_share_a_place_and_pictures_stay_off_faces(tmp_path):
    words = [(i * 0.5, i * 0.5 + 0.4, ch) for i, ch in enumerate("最重要的是第一步先備份")]
    sticker = tmp_path / "s.png"
    Image.new("RGBA", (50, 50), (255, 0, 0, 255)).save(sticker)
    beats = [{"kind": "callout", "at": "最重要", "text": "重點！", "seconds": 3},
             {"kind": "list", "at": "最重要", "items": ["先備份", "再清理"], "seconds": 3},
             {"kind": "illustration", "at": "第一步", "image": str(sticker)},
             {"kind": "callout", "at": "沒說過的話", "text": "x"}]
    face_top_left = [(0.1, 0.1, 0.3, 0.2)]
    out = storyboard.place(beats, words, 10.0, faces=face_top_left, aspect=16 / 9)
    regions = {c.position for c in out["captions"]}
    assert "upper" not in regions                                     # off the head at the top
    # Never on each other: 「center」 and 「chest」 share a strip of the frame (this test once
    # took them for two places), so the word leaves and the list takes its turn (2026-11-10).
    word = next(c for c in out["captions"] if "●" not in c.text)
    rows = [c for c in out["captions"] if "●" in c.text]
    assert rows and word.end <= min(c.start for c in rows)
    x, y = (float(v) for v in out["stickers"][0].position.split(","))
    assert not (x < 0.4 and y < 0.3)                                  # not on the face at top-left
    assert out["missed"] == ["沒說過的話"]
    assert ("pop" in [k for _t, k in out["sfx"]]) and ("impact" in [k for _t, k in out["sfx"]])


def test_counter_and_list_build_up_over_time():
    words = [(0.0, 0.5, "快"), (0.5, 1.0, "三倍")]
    out = storyboard.place([{"kind": "counter", "start": 1.0, "to": 3, "suffix": "倍"},
                            {"kind": "list", "start": 4.0, "items": ["一", "二", "三"]}], words, 10.0)
    counts = [c.text for c in out["captions"] if c.text.endswith("倍")]
    assert counts[0] == "0倍" and counts[-1] == "3倍" and len(counts) > 5
    lists = [c.text for c in out["captions"] if c.text.startswith("●")]
    assert [t.count("●") for t in lists] == [1, 2, 3]


def test_zoom_cuts_change_framing_by_sentence_around_the_face():
    words = [(i * 0.4, i * 0.4 + 0.35, "字") for i in range(30)]
    cuts = ve._zoom_cuts(words, (0.4, 0.3), 12.0)
    assert cuts and all(e.kind == "zoom_cut" and e.focus == (0.4, 0.3) for e in cuts)
    assert len({e.strength for e in cuts}) >= 2                       # not one zoom for everything
    scale, dx, dy = fx.camera_pose(cuts, cuts[0].start + 0.1, 12.0)
    assert scale > 1.05 and dx > 0 and dy > 0                         # framed towards the face


def test_word_box_subtitles_sit_above_the_platform_buttons():
    words = [(0.0, 0.3, "超"), (0.3, 0.6, "實用"), (0.6, 0.9, "的"), (0.9, 1.2, "方法")]
    caps, lines = ve._styled_captions("viral", words, None, dict(position="bottom", size="huge", color="white",
                                                                box=False, accent="#f2693c"), True, None)
    assert all(c.mark_box and c.position == "lower" for c in caps)
    assert sum(1 for c in caps if c.anim == "pop") == len(lines)       # each group bounces in once
    arr, ink, _ = ve._text_layer("超實用的方法", 720, 1280, "lower", "huge", "white", False, (0, 3), None, 1.0,
                                 "#f2693c", "粗黑", "outline", "#f2693c", "center", True)
    orange = (arr[..., 0] > 220) & (arr[..., 1] > 80) & (arr[..., 1] < 130) & (arr[..., 2] < 90)
    assert orange.sum() > 500 and 0.6 < ink[0] / 1280 < 0.75           # the word box, at ~70% height


def test_whip_and_light_leak_transitions():
    a = np.zeros((90, 160, 3), np.uint8)
    b = np.full((90, 160, 3), 200, np.uint8)
    whip = fx.transition("whip_left", a, b, 0.5)
    assert whip[:, :60].mean() < 120 < whip[:, 100:].mean() + 60
    assert fx.transition("light_leak", a, b, 0.5).mean() > fx.transition("crossfade", a, b, 0.5).mean()


def test_a_narration_is_timed_word_by_word_for_its_subtitles():
    from app.media import video_production as vp

    caps = vp._word_box_captions("讓你結交並肩作戰的好隊友", 1.0, 3.0, True, None, {"accent": "#ffcc00"}, "bottom")
    assert caps[0].start == 1.0 and abs(caps[-1].end - 4.0) < 0.05
    assert all(c.mark_box for c in caps) and all(b.start >= a.start for a, b in zip(caps, caps[1:]))
    sc = vp.Scene(narration="你好嗎", voice_seconds=1.5)
    sc.voice = object()
    words = vp._narration_words([sc], [2.0])
    assert [w[2] for w in words] == ["你", "好", "嗎"] and words[0][0] == 2.0 and abs(words[-1][1] - 3.5) < 1e-6
