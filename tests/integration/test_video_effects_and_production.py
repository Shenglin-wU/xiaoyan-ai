"""Effects, overlays and whole-video production, rendered for real (PyAV) and checked
in the pixels and samples of the result.

「剪影片可以做動畫轉場嗎？還有其他特效？」 -> glitch / flash / spin / blur transitions,
punch-in zoom, shake, flash, countdown, reverse, freeze frame, picture in picture,
split screen, green screen, a progress bar and a mosaic over faces. Then 「使用者只要
指令，他就可以自己完成」 -> video_produce: one call from a script to a finished film
(pictures, narration, subtitles, music) with nothing asked on the way.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import paths
from app.agent import executor
from app.tools import manifest

av = pytest.importorskip("av")


def _run(name, args):
    return executor.run_tool(name, args, confirmed=False)


def _ramp_clip(path: Path, seconds: float, size=(640, 360), fps=25) -> Path:
    """A clip that gets brighter every frame (so direction of play can be read back)."""
    box = av.open(str(path), "w")
    v = box.add_stream("libx264", rate=fps)
    v.width, v.height = size
    v.pix_fmt = "yuv420p"
    a = box.add_stream("aac", rate=48000, layout="stereo")
    written, n = 0, int(seconds * fps)
    for i in range(n):
        level = int(30 + 200 * i / max(1, n - 1))
        frame = av.VideoFrame.from_image(Image.new("RGB", size, (level, level, level))).reformat(format="yuv420p")
        frame.pts = i
        for p in v.encode(frame):
            box.mux(p)
        while written + 1024 <= int((i + 1) / fps * 48000):
            t = np.arange(written, written + 1024, dtype="float32") / 48000
            w = (0.2 * np.sin(2 * np.pi * 330 * t)).astype("float32")
            f = av.AudioFrame.from_ndarray(np.stack([w, w]), format="fltp", layout="stereo")
            f.sample_rate, f.pts = 48000, written
            for p in a.encode(f):
                box.mux(p)
            written += 1024
    for s in (v, a):
        for p in s.encode():
            box.mux(p)
    box.close()
    return path


@pytest.fixture()
def folder():
    f = paths.UPLOADS_PATH / "video_fx_test"
    f.mkdir(parents=True, exist_ok=True)
    return f


def _frames(path: Path):
    with av.open(str(path)) as box:
        return [f.to_ndarray(format="rgb24") for f in box.decode(video=0)]


def test_new_transitions_draw_between_the_shots():
    from app.media import video_effects as fx

    a = np.zeros((90, 160, 3), np.uint8)
    b = np.full((90, 160, 3), 200, np.uint8)
    mid = fx.transition("flash", a, b, 0.5).mean()
    assert 200 < mid < 250                    # bright at the middle, never a full white frame
    assert fx.transition("blur", a, b, 0.99).mean() > 180                 # arrives at b
    g = fx.transition("glitch", np.tile(np.arange(160, dtype=np.uint8), (90, 1))[..., None].repeat(3, 2), b, 0.3)
    assert not np.array_equal(g[..., 0], g[..., 2])                        # colour planes pulled apart
    spun = fx.transition("spin", np.dstack([np.tile(np.arange(160, dtype=np.uint8), (90, 1))] * 3), b, 0.3)
    assert spun.shape == a.shape and spun.min() >= 0                       # no black corners: reflected
    for kind in ("flash", "glitch", "spin", "blur"):
        assert kind in fx.OVERLAP_TRANSITIONS


def test_reverse_freeze_overlays_effects_and_progress_bar(folder):
    from app.media import video_editor as ve
    from app.media import video_effects as fx

    a = _ramp_clip(folder / "ramp.mp4", 3)
    inset = _ramp_clip(folder / "inset.mp4", 3, size=(360, 640))
    green = folder / "green.png"
    pic = Image.new("RGB", (640, 360), (0, 200, 0))
    ImageDraw.Draw(pic).ellipse((270, 130, 370, 230), fill=(230, 30, 30))
    pic.save(green)
    plan = ve.Plan(clips=[ve.Clip(a, reverse=True, freeze=1.0), ve.Clip(a, end=2)], aspect="16:9",
                   transition="none",
                   effects=[fx.Effect("zoom_punch", 0.2, 0.9), fx.Effect("countdown", 4.0, 6.0)],
                   overlays=[fx.Overlay(inset, 0.0, 2.0, "top-right"), fx.Overlay(green, 4.0, 5.0, "full", chroma_key=True)],
                   progress_bar="yellow")
    out = ve.edit(plan, folder / "fx.mp4")
    assert out["checks"]["frames_ok"] and out["checks"]["duration_ok"]
    assert abs(out["seconds"] - 6.0) < 0.15                                  # 3 s + 1 s held + 2 s
    frames = _frames(folder / "fx.mp4")
    fps = out["fps"]
    H, W = frames[0].shape[:2]
    luma = [f[H // 3:2 * H // 3, W // 4:W // 2].mean() for f in frames]
    assert luma[int(0.3 * fps)] > luma[int(2.5 * fps)] + 60                  # backwards: bright to dark
    assert abs(luma[int(3.2 * fps)] - luma[int(3.8 * fps)]) < 3              # held
    corner = frames[int(1.0 * fps)][int(H * 0.1):int(H * 0.3), int(W * 0.85):int(W * 0.95)]
    assert abs(corner.astype(float).mean() - frames[int(1.0 * fps)][H // 2, W // 3].astype(float).mean()) > 5
    keyed = frames[int(4.5 * fps)]
    assert keyed[H // 2, W // 2, 0] > 150 and keyed[H // 2, W // 2, 1] < 120   # the red ball, over the shot
    assert keyed[int(H * 0.2), int(W * 0.1), 1] < 150                         # green gone around it
    bar_early, bar_late = frames[int(1.0 * fps)][H - 2], frames[int(5.0 * fps)][H - 2]
    yellowish = lambda row: int(((row[:, 0] > 180) & (row[:, 1] > 160) & (row[:, 2] < 120)).sum())  # noqa: E731
    assert yellowish(bar_late) > yellowish(bar_early) > 0                    # the bar grows


def test_split_screen_shows_both_shots(folder):
    from app.media import video_editor as ve
    from app.media import video_effects as fx

    dark = folder / "dark.png"
    Image.new("RGB", (640, 360), (20, 20, 20)).save(dark)
    light = folder / "light.png"
    Image.new("RGB", (640, 360), (230, 230, 230)).save(light)
    out = ve.edit(ve.Plan(clips=[ve.Clip(dark, seconds=2)], aspect="16:9", photo_motion=False,
                          overlays=[fx.Overlay(light, 0.0, 2.0, "right")]), folder / "split.mp4")
    f = _frames(Path(out["path"]))[10]
    W = f.shape[1]
    assert f[:, : W // 2 - 4].mean() < 60 and f[:, W // 2 + 4:].mean() > 180


def test_video_edit_takes_the_new_options(folder):
    a = _ramp_clip(folder / "tool.mp4", 3)
    r = _run("video_edit", {"clips": [{"path": str(a), "reverse": True}, {"path": str(a), "end": 2, "freeze": 0.5}],
                            "transition": "glitch",
                            "effects": [{"type": "shake", "start": 0.5, "end": 1.2},
                                        {"type": "flash", "start": 2.0}],
                            "overlays": [{"path": str(a), "start": 0, "end": 1.5, "layout": "bottom-left"}],
                            "progress_bar": True})
    assert r.success and r.verified, r.error_message
    assert 4.5 < r.data["seconds"] < 5.6
    manifest.record([{"tool_name": "video_edit", "test_name": "test_video_edit_takes_the_new_options",
                      "passed": True}])


def test_face_mosaic_runs_windows_detector_and_says_what_it_found(folder, monkeypatch):
    from app.media import face_blur
    from app.media import video_editor as ve

    img = np.full((200, 200, 3), 128, np.uint8)
    img[60:140, 60:140] = np.random.default_rng(1).integers(0, 255, (80, 80, 3))
    before = img.copy()
    face_blur.pixelate(img, (70, 70, 60, 60))
    assert not np.array_equal(img[70:130, 70:130], before[70:130, 70:130])
    assert np.array_equal(img[:20], before[:20])                            # outside the box untouched

    plain = folder / "noface.png"
    Image.new("RGB", (640, 360), (90, 140, 200)).save(plain)
    out = ve.edit(ve.Plan(clips=[ve.Clip(plain, seconds=1.0)], aspect="16:9", blur_faces=True), folder / "nf.mp4")
    found = out["checks"]["faces"]
    if face_blur.available():
        assert found["ok"] and found["with_faces"] == 0 and found["samples"] >= 4
    # No detector: the film is still made and says so, never a fake 「done」.
    monkeypatch.setattr(face_blur, "detect", lambda pictures, **k: None)
    out = ve.edit(ve.Plan(clips=[ve.Clip(plain, seconds=1.0)], aspect="16:9", blur_faces=True), folder / "nf2.mp4")
    assert out["checks"]["faces"]["ok"] is False and out["checks"]["faces"]["reason"] == "no_detector"
    from app.tools.video import _faces_line

    assert "沒有做成" in _faces_line(out["checks"]["faces"])


def _tone_wav(seconds: float, rate=24000) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    pcm = (0.5 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 3 * t) > 0)).astype(np.float32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((pcm * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _png(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (720, 1280), color).save(buf, "PNG")
    return buf.getvalue()


def test_video_produce_makes_a_whole_film_and_revises_one_scene(monkeypatch):
    """One call: pictures drawn, narration spoken, subtitles and music, cut together;
    then 「第二段的圖換掉」 redraws that picture only and keeps every voice."""
    from app.agent.providers import audio_gen, image_gen

    drawn, spoken = [], []
    colors = iter([(200, 60, 60), (60, 200, 60), (60, 60, 200), (200, 200, 60), (120, 40, 160)])

    def fake_draw(prompt, aspect="1:1", references=None, timeout=150.0, free=True):
        drawn.append(prompt)
        return {"ok": True, "png": _png(next(colors))}

    def fake_speak(text, voice="Kore"):
        spoken.append(text)
        return _tone_wav(1.2 + 0.05 * len(text)), ""

    monkeypatch.setattr(image_gen, "generate", fake_draw)
    monkeypatch.setattr(audio_gen, "synthesize_speech", fake_speak)
    script = {"title": "台南小吃", "aspect": "9:16", "music_mood": "cheerful", "transition": "mix",
              "scenes": [{"narration": "來台南，一定要吃牛肉湯。", "picture": "a bowl of beef soup", "text": "牛肉湯",
                          "effect": "zoom_punch"},
                         {"narration": "再來一份虱目魚粥，清爽又鮮甜。", "picture": "milkfish congee"},
                         {"narration": "最後別忘了來碗豆花！", "picture": "tofu pudding", "motion": "left"}]}
    r = _run("video_produce", script)
    assert r.success and r.verified, r.error_message
    assert len(drawn) == 3 and len(spoken) == 3
    assert all("No text" in p for p in drawn)                               # words are set, never drawn
    d = r.data
    assert d["width"] == 1080 and d["height"] == 1920 and d["has_audio"]
    assert [s["drawn"] for s in d["scenes"]] == ["ai_picture"] * 3 and d["voiced"] == 3
    assert d["checks"]["duration_ok"] and d["checks"]["frames_ok"]
    assert "AI 畫的畫面 3 段" in r.summary and "旁白 3 段" in r.summary
    # Scene 2 is green, and its scene lasts at least as long as its narration.
    lengths = [s["seconds"] for s in d["scenes"]]
    assert lengths[1] > 1.2 + 0.05 * len(script["scenes"][1]["narration"])
    frames = _frames(Path(d["local_path"]))
    mid2 = frames[int((lengths[0] + lengths[1] / 2 - 0.3) * d["fps"])]
    assert mid2[200:400, 100:300, 1].mean() > mid2[200:400, 100:300, 0].mean() + 60
    manifest.record([{"tool_name": "video_produce",
                      "test_name": "test_video_produce_makes_a_whole_film_and_revises_one_scene",
                      "passed": True}])

    drawn.clear()
    spoken.clear()
    r2 = _run("video_produce", {"revise_last": True,
                                "scenes": [{"index": 2, "picture": "a night market stall"}]})
    assert r2.success, r2.error_message
    assert len(drawn) == 1 and "night market" in drawn[0] and spoken == []   # only that picture redone
    frames = _frames(Path(r2.data["local_path"]))
    mid2 = frames[int((lengths[0] + lengths[1] / 2 - 0.3) * r2.data["fps"])]
    # The fourth picture drawn (yellow) replaced the green one; the others are the same.
    assert mid2[200:400, 100:300, 0].mean() > 150 and mid2[200:400, 100:300, 1].mean() > 150

    r3 = _run("video_produce", {"revise_last": True, "voice": "Puck"})
    assert r3.success and len(spoken) == 3                                   # a new voice re-speaks all


def test_video_produce_without_ai_still_makes_the_film_and_says_so(monkeypatch):
    from app.agent.providers import audio_gen, image_gen
    from app.tools import video_produce

    monkeypatch.setattr(image_gen, "generate", lambda *a, **k: {"ok": False, "error": "no_gemini_key"})
    from app.agent.providers import free_image   # no picture service at all: cards
    monkeypatch.setattr(free_image, "generate", lambda *a, **k: {"ok": False, "error": "offline"})
    monkeypatch.setattr(audio_gen, "synthesize_speech", lambda *a, **k: (None, "no_key"))
    monkeypatch.setattr(video_produce, "_sapi", lambda text, out: False)
    r = _run("video_produce", {"title": "週年慶", "aspect": "16:9", "music_mood": "none",
                               "scenes": [{"narration": "感謝大家一路支持。", "text": "十週年"},
                                          {"narration": "全館八折，就在這週末。", "text": "全館八折"}]})
    assert r.success, r.error_message
    assert [s["drawn"] for s in r.data["scenes"]] == ["card", "card"] and r.data["voiced"] == 0
    assert "文字卡" in r.summary and "旁白沒做出來" in r.summary


def test_a_film_in_the_making_says_where_it_is(monkeypatch):
    """A whole film took a minute behind 「我正在操作。」; now each stage is reported."""
    from app.agent import progress_bus as pb
    from app.agent.providers import audio_gen, image_gen

    monkeypatch.setattr(image_gen, "generate", lambda *a, **k: {"ok": True, "png": _png((90, 120, 200))})
    monkeypatch.setattr(audio_gen, "synthesize_speech", lambda text, voice="Kore": (_tone_wav(1.5), ""))
    got = []
    with pb.tool_scope(pb.Emitter(got.append), "video_produce"):
        r = _run("video_produce", {"title": "進度", "music_mood": "none",
                                   "scenes": [{"narration": "第一段。", "picture": "a"},
                                              {"narration": "第二段。", "picture": "b"}]})
    assert r.success, r.error_message
    said = [e["message"] for e in got]
    assert any("共 2 段" in m for m in said)
    assert any("畫面 2/2 段完成" in m for m in said)
    assert any("開始剪接" in m for m in said)


def test_video_edit_reads_the_footage_and_dresses_it(folder, monkeypatch):
    """caption_style auto + auto_effects: the footage is read (someone talking to camera,
    a lively pace) and gets pop subtitles plus a punch-in where a point is stressed."""
    from app.media import design
    from app.tools import video as video_tool

    clip = _ramp_clip(folder / "talk.mp4", 10)
    said = ["大家", "好", "今天", "教", "你", "一個", "超", "實用", "的", "方法", "最", "重要", "的", "是",
            "千萬", "不要", "跳過", "做完", "就", "快", "三倍"]
    words = [[0.3 + i * 0.42, 0.3 + i * 0.42 + 0.38, w] for i, w in enumerate(said)]

    def hearing(words_wanted=False):
        return lambda wav: {"ok": True, "segments": [[0.3, 9.5, "".join(said)]], "words": words}

    monkeypatch.setattr(video_tool, "_transcriber", lambda words=False: hearing(words))
    monkeypatch.setattr(design, "faces_in_many", lambda imgs: [[(0.3, 0.2, 0.3, 0.3)]] * len(imgs))
    monkeypatch.setattr(design, "faces_in", lambda img: [])
    r = _run("video_edit", {"clips": [{"path": str(clip)}], "aspect": "9:16", "auto_captions": True,
                            "caption_style": "auto", "auto_effects": True})
    assert r.success, r.error_message
    # Words keep one colour unless the owner asks (2026-10-26).
    assert "對著鏡頭講話" in r.summary and "整句同一個顏色" in r.summary
    moments = r.data["checks"]["auto_moments"]
    stressed = [words[i][0] for i, w in enumerate(said) if w in ("超", "最", "千萬", "不要", "三倍")]
    assert moments and all(any(abs(m - t) < 0.2 for t in stressed) for m in moments)
    assert "重點放大" in r.summary

    info = _run("video_info", {"paths": [str(clip)], "understand": True})
    assert info.success and info.data["recommendation"]["caption_style"] == "viral"
    assert "對著鏡頭講話" in info.summary
    manifest.record([{"tool_name": "video_info", "test_name": "test_video_edit_reads_the_footage_and_dresses_it",
                      "passed": True}])


def _sticker_png(aspect="1:1", **_k):
    img = Image.new("RGB", (512, 512), (217, 217, 217))
    ImageDraw.Draw(img).ellipse((150, 150, 360, 360), fill=(40, 120, 230))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return {"ok": True, "png": buf.getvalue()}


def test_a_high_view_edit_with_a_storyboard(folder, monkeypatch):
    """edit_style viral + storyboard: word-box subtitles, zoom cuts, an illustration,
    a cut-away, a callout, a list and a counter on what is said, with sound on each."""
    from app.agent.providers import image_gen
    from app.media import design
    from app.tools import video as video_tool

    clip = _ramp_clip(folder / "viral.mp4", 10)
    said = ["今天", "教", "你", "一個", "超", "實用", "的", "方法", "第一步", "先", "備份", "最", "重要", "的", "是",
            "千萬", "不要", "跳過", "電腦", "會", "快", "三倍"]
    words = [[0.3 + i * 0.42, 0.3 + i * 0.42 + 0.38, w] for i, w in enumerate(said)]
    monkeypatch.setattr(video_tool, "_transcriber", lambda words_=False, **k: (
        lambda wav: {"ok": True, "segments": [[0.3, 9.5, "".join(said)]], "words": words}))
    monkeypatch.setattr(design, "faces_in_many", lambda imgs: [[(0.35, 0.2, 0.3, 0.3)]] * len(imgs))
    monkeypatch.setattr(design, "faces_in", lambda img: [])
    monkeypatch.setattr(image_gen, "generate", lambda prompt, aspect="1:1", **k: _sticker_png(aspect))
    r = _run("video_edit", {"clips": [{"path": str(clip)}], "aspect": "9:16", "edit_style": "viral",
                            "title": "電腦變快",
                            "storyboard": [
                                {"kind": "illustration", "at": "實用的方法", "prompt": "a light bulb"},
                                {"kind": "broll", "at": "備份", "prompt": "a hard drive"},
                                {"kind": "callout", "at": "最重要", "text": "別跳過！"},
                                {"kind": "list", "at": "第一步", "items": ["先備份", "再清理"]},
                                {"kind": "counter", "at": "快三倍", "to": 3, "suffix": "倍"}]})
    assert r.success, r.error_message
    checks = r.data["checks"]
    assert sorted(checks["dressing"]["placed"]) == sorted(["illustration", "broll", "callout", "list", "counter"])
    # A few sounds, not one on every cut and caption (100 high-view Shorts: median 3).
    assert 2 <= checks["sound_effects"] <= 4
    assert "插圖 1 個" in r.summary and "每句換一次景別" in r.summary and "音效" in r.summary
    manifest.record([{"tool_name": "video_edit", "test_name": "test_a_high_view_edit_with_a_storyboard",
                      "passed": True}])


def test_an_energetic_film_gets_the_high_view_dressing(monkeypatch):
    from app.agent.providers import audio_gen, image_gen

    def draw(prompt, aspect="1:1", **k):
        return _sticker_png() if "sticker" in prompt else {"ok": True, "png": _png((200, 90, 40))}

    monkeypatch.setattr(image_gen, "generate", draw)
    monkeypatch.setattr(audio_gen, "synthesize_speech", lambda text, voice="Kore": (_tone_wav(2.0), ""))
    r = _run("video_produce", {"title": "籃球營", "music_mood": "energetic",
                               "scenes": [{"narration": "準備好稱霸球場了嗎？", "picture": "a ball", "text": "稱霸球場"},
                                          {"narration": "專業教練帶你練出三倍實力！", "picture": "a coach"}],
                               "storyboard": [{"kind": "counter", "at": "三倍", "to": 3, "suffix": "倍"},
                                              {"kind": "illustration", "at": "專業教練", "prompt": "a whistle"}]})
    assert r.success, r.error_message
    assert r.data["checks"]["sound_effects"] >= 2
    assert "同一個顏色" in r.summary and "正在說的字" not in r.summary


def test_a_viral_edit_opens_on_its_hook_loops_moves_on_the_beat_and_ships_every_shape(folder, monkeypatch):
    """The eight follow-ups, rendered: a cold open on the strongest line and an ending
    that loops, the edit's own check, the music's beat, the owner's own cut-away, a
    16:9 copy and a cover - each file read back."""
    from app.agent.providers import image_gen
    from app.media import design
    from app.media import video_transcript as vt
    from app.tools import video as video_tool

    clip = _ramp_clip(folder / "hooked.mp4", 10)
    said = [(0.3, 0.7, "大家"), (0.7, 1.1, "好。"), (1.8, 2.2, "今天"), (2.2, 2.6, "教你"), (2.6, 3.2, "整理電腦。"),
            (4.0, 4.4, "第一步"), (4.4, 4.8, "先"), (4.8, 5.3, "備份。"),
            (6.0, 6.4, "千萬"), (6.4, 6.8, "不要"), (6.8, 7.3, "跳過"), (7.3, 7.9, "這三步！")]
    words = [[s, e, w] for s, e, w in said]
    monkeypatch.setattr(video_tool, "_transcriber", lambda words_=False, **k: (
        lambda wav: {"ok": True, "segments": [[0.3, 7.9, "".join(w for _s, _e, w in said)]], "words": words}))
    monkeypatch.setattr(vt, "known_words", lambda p: [tuple(w) for w in words])
    monkeypatch.setattr(design, "faces_in_many", lambda imgs: [[(0.35, 0.2, 0.3, 0.3)]] * len(imgs))
    monkeypatch.setattr(design, "faces_in", lambda img: [(0.35, 0.2, 0.3, 0.3)])
    monkeypatch.setattr(image_gen, "generate", lambda prompt, aspect="1:1", **k: _sticker_png(aspect))
    own = folder / "我的硬碟.png"
    Image.new("RGB", (540, 960), (30, 160, 90)).save(own)
    monkeypatch.setattr(video_tool, "_own_footage_finder", lambda: (lambda q: own if "硬碟" in q else None))
    # Every film is steady unless the owner asks for moves (2026-11-02); this one asks.
    from app.agent import turn_context
    turn_context.set_owner_text("剪成短影音，畫面跟著節奏動")
    r = _run("video_edit", {"clips": [{"path": str(clip)}], "aspect": "9:16", "edit_style": "viral",
                            "music_mood": "energetic", "also_formats": ["16:9"], "loop": True,
                            "storyboard": [{"kind": "broll", "at": "備份", "find": "硬碟"}]})
    assert r.success, r.error_message
    assert "鉤子" in r.summary and "循環" in r.summary and "自己檢查" in r.summary
    assert "我的硬碟.png" in r.summary
    checks = r.data["checks"]
    # Beat pulses come in bursts after the peaks and at the close, never all the way
    # through (the owner found a pulse every second uncomfortable to watch).
    assert 1 <= checks["beat_pulses"] <= checks["measured"]["seconds"] / 6 + 3 and "review" in checks
    extra = r.data["extra_files"]
    wide = next(f for f in extra if f["local_path"].endswith("_16x9.mp4"))
    with av.open(wide["local_path"]) as box:
        v = box.streams.video[0]
        assert v.width > v.height and float(box.duration) / 1e6 > 5
    cover_png = next(f for f in extra if f["local_path"].endswith(".png"))
    with Image.open(cover_png["local_path"]) as im:
        assert abs(im.width / im.height - 9 / 16) < 0.02
    manifest.record([{"tool_name": "video_edit",
                      "test_name": "test_a_viral_edit_opens_on_its_hook_loops_moves_on_the_beat_and_ships_every_shape",
                      "passed": True}])


def test_a_produced_film_comes_with_its_other_shape_and_a_cover(monkeypatch):
    from app.agent.providers import audio_gen, image_gen

    monkeypatch.setattr(image_gen, "generate", lambda prompt, aspect="1:1", **k: {"ok": True,
                                                                                    "png": _png((200, 90, 40))})
    monkeypatch.setattr(audio_gen, "synthesize_speech", lambda text, voice="Kore": (_tone_wav(2.0), ""))
    r = _run("video_produce", {"title": "籃球營", "music_mood": "cheerful", "also_formats": ["1:1"],
                               "scenes": [{"narration": "準備好稱霸球場了嗎？", "picture": "a ball"},
                                          {"narration": "專業教練帶你練出三倍實力！", "picture": "a coach"}]})
    assert r.success, r.error_message
    extra = r.data["extra_files"]
    square = next(f for f in extra if f["local_path"].endswith("_1x1.mp4"))
    with av.open(square["local_path"]) as box:
        v = box.streams.video[0]
        assert abs(v.width - v.height) <= 2
    assert any(f["local_path"].endswith("_封面.png") for f in extra) and "封面" in r.summary
    manifest.record([{"tool_name": "video_produce",
                      "test_name": "test_a_produced_film_comes_with_its_other_shape_and_a_cover", "passed": True}])
