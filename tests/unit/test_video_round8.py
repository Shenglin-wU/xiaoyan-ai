"""The eight things a high-view edit still lacked: a hook and a loop, checking its own
cut, keeping words off what the picture is about, moving on the music's beat,
subtitle looks chosen by the film, the owner's own b-roll, other screen shapes and a
cover - and the speed to do all of it."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app.media import cover, design, edit_review, footage_read, storyboard, video_finder
from app.media import video_editor as ve
from app.media import video_effects as fx


# ── 1. hook + loop ──

def test_the_strongest_line_is_found_for_the_cold_open_but_never_the_first_one():
    words = [(0.0, 0.4, "大家"), (0.4, 0.8, "好。"),
             (1.5, 1.9, "今天"), (1.9, 2.3, "教你"), (2.3, 2.8, "整理電腦。"),
             (3.5, 3.9, "千萬"), (3.9, 4.3, "不要"), (4.3, 4.8, "跳過"), (4.8, 5.3, "這三步！")]
    hook = footage_read.best_hook(words)
    assert hook is not None and hook["text"].startswith("千萬") and hook["index"] > 0
    # Nothing stands out: no cold open is forced on the film.
    flat = [(i * 2.0, i * 2.0 + 1.6, f"句子{i}。") for i in range(4)]
    assert footage_read.best_hook(flat) is None


def test_hook_and_loop_add_a_cold_open_and_a_closing_frame(monkeypatch, tmp_path):
    from app.media import video_transcript as vt
    from app.tools import video as tool

    clip = tmp_path / "talk.mp4"
    clip.write_bytes(b"x")
    words = [(0.0, 0.4, "大家"), (0.4, 0.8, "好。"), (1.5, 2.8, "今天教你整理電腦。"),
             (3.5, 5.3, "千萬不要跳過這三步！")]
    monkeypatch.setattr(vt, "known_words", lambda p: words)
    plan = ve.Plan(clips=[ve.Clip(clip, start=0.0, end=6.0)], viral=True)
    # The hook opens a viral edit on its own, with a hard cut back into the story; the
    # loop only when asked (two thirds of 100 high-view Shorts simply end).
    alone = ve.Plan(clips=[ve.Clip(clip, start=0.0, end=6.0)], viral=True)
    assert "循環" not in tool._hook_and_loop(alone, {}) and len(alone.clips) == 2
    assert alone.first_transition == "none"
    note = tool._hook_and_loop(plan, {"loop": True})
    assert len(plan.clips) == 3 and plan.first_transition == "none" and plan.last_transition == "crossfade"
    assert plan.clips[0].start < 3.5 < plan.clips[0].end and plan.hook_text.startswith("千萬")
    assert plan.clips[-1].freeze > 0 and plan.skip_until > 0
    assert "鉤子" in note and "循環" in note
    off = ve.Plan(clips=[ve.Clip(clip, start=0.0, end=6.0)], viral=True)
    assert tool._hook_and_loop(off, {"hook": False, "loop": False}) == "" and len(off.clips) == 1


# ── 2. the edit checks itself ──

def test_a_still_stretch_is_filled_and_a_picture_on_the_words_moves():
    plan = ve.Plan(clips=[], caption_style="plain")
    plan.stickers = [fx.Sticker(image=Path("a.png"), start=1.0, end=3.0, position="0.50,0.86", size=0.3)]
    caps = [ve.Caption("字幕", 0.5, 3.5, position="bottom")]
    found = edit_review.plan_review(plan, caps, cuts=[], total=12.0, size=(720, 1280))
    assert found["moved"] == [1.0] and plan.stickers[0].position.endswith(("0.18", "0.30", "0.45"))
    assert found["filled"] and any(e.kind == "zoom_slow" for e in plan.effects)
    times = edit_review.change_times([], plan.effects, plan.stickers, [], caps, total=12.0)
    assert not edit_review.still_stretches(times)


# ── 3. words off the subject, not only off faces ──

def _subject_picture():
    img = Image.new("RGB", (640, 640), (200, 200, 205))
    ImageDraw.Draw(img).ellipse((380, 90, 560, 270), fill=(220, 40, 30))
    return img


def test_the_subject_of_a_picture_without_people_is_found():
    box = design.subject_box(_subject_picture())
    assert box is not None
    x, y, w, h = box
    assert 0.5 < x + w / 2 < 0.95 and 0.05 < y + h / 2 < 0.5
    assert design.subject_box(Image.new("RGB", (320, 320), (128, 128, 128))) is None


def test_storyboard_text_keeps_off_the_subject():
    words = [(i * 0.3, i * 0.3 + 0.3, ch) for i, ch in enumerate("這碗湯真的很好喝大家一定要試試看")]
    beats = [{"kind": "callout", "at": "真的很好喝", "text": "超好喝"}]
    free = storyboard.place([dict(b) for b in beats], words, 6.0, aspect=9 / 16)
    taken = storyboard.place([dict(b) for b in beats], words, 6.0, aspect=9 / 16,
                             subjects=[((0.1, 0.15, 0.8, 0.3), 0.0, 6.0)])
    assert free["captions"][0].position == "upper"
    assert taken["captions"][0].position != "upper"


# ── 4. the picture moves on the music's beat ──

def test_a_pulse_leans_in_on_the_hit_and_settles():
    e = fx.Effect("pulse", 1.0, 1.3)
    assert fx.camera_pose([e], 1.0, 10.0)[0] > 1.03
    assert fx.camera_pose([e], 1.28, 10.0)[0] < 1.002
    assert fx.camera_pose([e], 2.0, 10.0)[0] == 1.0
    assert "pulse" in fx.CAMERA_EFFECTS and "pulse" in fx.EFFECTS


def _click_track(path: Path, bpm: float, seconds: float) -> None:
    rate = 22050
    pcm = np.zeros(int(rate * seconds), dtype=np.float32)
    step = 60.0 / bpm
    for k in range(int(seconds / step)):
        a = int(k * step * rate)
        n = min(600, pcm.shape[0] - a)
        pcm[a:a + n] += np.sin(np.arange(n) * 2 * math.pi * 1000 / rate) * np.exp(-np.arange(n) / 120)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(pcm, -1, 1) * 30000).astype(np.int16).tobytes())


def test_pulses_follow_the_music_and_its_start(tmp_path):
    music = tmp_path / "beat.wav"
    _click_track(music, 90.0, 8.0)
    # In bursts after the film's peaks and in its closing stretch, never all the way
    # through (owner: the picture kept jumping and was uncomfortable to watch).
    pulses = ve._beat_pulses(music, 0.0, 30.0, peaks=[2.0])
    assert 4 <= len(pulses) <= 5 and all(p.kind == "pulse" for p in pulses)
    burst = [p.start for p in pulses if p.start < 10]
    assert all(3.0 <= t < 6.0 for t in burst)
    gaps = np.diff(burst)
    assert len(gaps) and np.allclose(gaps, 60 / 90, atol=0.05)     # every beat at a slow tempo
    assert all(p.start >= 30 * 0.82 for p in pulses if p.start >= 10)
    pulses = ve._beat_pulses(music, 0.0, 12.0)
    late = ve._beat_pulses(music, 1.0, 12.0)
    assert abs((late[0].start % (60 / 90)) - (pulses[0].start % (60 / 90))) > 0.05 or \
        late[0].start != pulses[0].start
    assert ve._beat_pulses(tmp_path / "missing.wav", 0.0, 10.0) == []


# ── 5. subtitle looks chosen by the film ──

def test_caption_look_is_read_from_the_film():
    busy_pic = Image.fromarray((np.random.default_rng(1).random((320, 320, 3)) * 255).astype("uint8"))
    calm_pic = Image.new("RGB", (320, 320), (90, 120, 160))
    # No background behind the words unless asked for: the letters carry the effect
    # (text_fx) and read on a busy picture by themselves.
    assert design.caption_look("high", busy_pic) == "color"
    assert design.caption_look("high", calm_pic) == "color"
    assert design.caption_look("low", calm_pic) == "underline"
    looks = {design.caption_look("medium", calm_pic, key=f"film{i}") for i in range(12)}
    assert looks == {"underline", "color"}                          # two that suit, by the film's seed


def test_each_subtitle_look_draws_differently():
    drawn = {}
    for look in design.CAPTION_LOOKS:
        arr, _ink, _yuv = ve._text_layer("記得先備份", 360, 640, "lower", "huge", "white", False, (2, 4), None,
                                         1.0, "#e8572a", "", "plain" if look == "card" else "outline",
                                         "#e8572a", "center", True, look)
        drawn[look] = arr
    assert len({a.tobytes() for a in drawn.values()}) == 4
    card = drawn["card"]
    light = (card[..., 3] > 200) & (card[..., :3].min(axis=2) > 230)
    assert light.sum() > 2000                                        # the card behind the words


# ── 6. the owner's own b-roll ──

def test_finder_walks_once_and_matches_half_the_words(tmp_path, monkeypatch):
    (tmp_path / "台南旅遊").mkdir()
    soup = tmp_path / "台南旅遊" / "牛肉湯.jpg"
    soup.write_bytes(b"\xff" * 5000)
    (tmp_path / "其他.jpg").write_bytes(b"\xff" * 5000)
    monkeypatch.setattr(video_finder, "readable", lambda p: True)
    walks = []
    real_scan = video_finder.scan
    monkeypatch.setattr(video_finder, "scan", lambda *a, **k: walks.append(1) or real_scan(*a, **k))
    look = video_finder.finder(("image",), folders=[str(tmp_path)])
    assert look("台南 牛肉湯") == soup
    assert look("牛肉湯 早餐") == soup                              # half the words is enough
    assert look("火鍋") is None and look("") is None
    assert len(walks) == 1


def test_storyboard_uses_the_owners_picture_before_drawing(tmp_path):
    own = tmp_path / "牛肉湯.jpg"
    Image.new("RGB", (64, 64), (200, 80, 40)).save(own)
    asked = []

    def draw(prompt, aspect):
        asked.append(prompt)
        buf = __import__("io").BytesIO()
        Image.new("RGB", (64, 64)).save(buf, "PNG")
        return buf.getvalue()

    beats = [{"kind": "broll", "find": "牛肉湯", "prompt": "beef soup"},
             {"kind": "broll", "find": "火鍋"}]
    got, notes = storyboard.prepare(beats, tmp_path / "work", "9:16", draw=draw,
                                    find=lambda q: own if "牛肉湯" in q else None)
    assert got[0]["image"] == str(own) and "牛肉湯.jpg" in notes[0]
    assert got[1].get("image") and asked and "火鍋" in asked[0]


# ── 7. other shapes and a cover ──

def test_other_shapes_are_copies_taken_before_rendering(tmp_path):
    photo = tmp_path / "a.jpg"
    plan = ve.Plan(clips=[ve.Clip(photo)], aspect="9:16", effects=[fx.Effect("flash", 1.0)])
    shapes = ve.plans_for_shapes(plan, ["16:9", "9:16", "1:1", "16:9", "bogus"])
    assert [a for a, _p in shapes] == ["16:9", "1:1"]
    wide = shapes[0][1]
    wide.effects.append(fx.Effect("glitch", 2.0))
    assert len(plan.effects) == 1 and plan.aspect == "9:16"
    assert wide.fit == "blur"                                        # a photo is shown whole, not cut to a strip
    assert ve.variant_path(tmp_path / "片.mp4", "16:9").name == "片_16x9.mp4"


def test_the_cover_picks_the_clear_frame_and_keeps_the_title_off_faces(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    sharp = Image.fromarray((rng.random((720, 1280, 3)) * 120 + 60).astype("uint8"))
    blurry = sharp.resize((64, 36)).resize((1280, 720))
    assert cover.pick([blurry, sharp]) == 1
    # A face beats a little extra sharpness.
    from PIL import ImageFilter

    softer = sharp.filter(ImageFilter.GaussianBlur(0.6))
    assert cover.pick([sharp, softer], [[], [(0.4, 0.2, 0.2, 0.3)]]) == 1
    framed = cover.framed(sharp, "9:16", [(0.7, 0.2, 0.1, 0.2)])
    assert abs(framed.width / framed.height - 9 / 16) < 0.01

    monkeypatch.setattr(design, "faces_in_many", lambda imgs: [[] for _ in imgs])
    monkeypatch.setattr(design, "faces_in", lambda img: [(0.3, 0.05, 0.4, 0.3)])
    pic = tmp_path / "p.png"
    sharp.save(pic)
    got = cover.make([pic], tmp_path / "封面.png", title="電腦提速秘訣", aspect="9:16")
    assert got and Path(got["path"]).exists() and got["title_position"] != "top"
    assert abs(got["width"] / got["height"] - 9 / 16) < 0.01
    assert cover.make([], tmp_path / "none.png") is None


def test_every_file_a_tool_made_becomes_an_artifact():
    from app import paths
    from app.agent import loop
    from app.tools.results import ToolResult

    home = paths.ARTIFACTS_PATH / "round8"
    home.mkdir(parents=True, exist_ok=True)
    main, wide, cov = (home / n for n in ("a.mp4", "a_16x9.mp4", "a_封面.png"))
    for f in (main, wide, cov):
        f.write_bytes(b"0" * 100)
    result = ToolResult(success=True, executed=True, verified=True, summary="ok", data={
        "local_path": str(main), "extra_files": [
            {"local_path": str(wide), "mime_type": "video/mp4", "artifact_type": "video"},
            {"local_path": str(cov), "mime_type": "image/png", "artifact_type": "image"}]})
    ctx: dict = {}
    loop._track_artifacts(ctx, "c1", "video_edit", result)
    assert len(ctx.get("artifacts") or []) == 3
