"""video_info / video_edit through the real executor, on real (synthetic) MP4 files.

「小言是否可以自己剪影片?」 - it could not. These clips are made here with PyAV, cut,
joined, reframed, sped up, captioned and scored, and every result is opened again.
"""

from __future__ import annotations

from pathlib import Path

import av
import numpy as np
import pytest
from PIL import Image

from app import paths
from app.agent import executor
from app.tools import manifest

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")


def _clip(path: Path, seconds: float, color, size=(640, 360), fps=25, tone=440.0) -> Path:
    box = av.open(str(path), "w")
    video = box.add_stream("libx264", rate=fps)
    video.width, video.height = size
    video.pix_fmt = "yuv420p"
    audio = box.add_stream("aac", rate=48000, layout="stereo")
    written = 0
    for i in range(int(seconds * fps)):
        frame = av.VideoFrame.from_image(Image.new("RGB", size, color)).reformat(format="yuv420p")
        frame.pts = i
        for packet in video.encode(frame):
            box.mux(packet)
        while written + 1024 <= int((i + 1) / fps * 48000):
            t = np.arange(written, written + 1024, dtype="float32") / 48000
            wave = (0.2 * np.sin(2 * np.pi * tone * t)).astype("float32")
            sound = av.AudioFrame.from_ndarray(np.stack([wave, wave]), format="fltp", layout="stereo")
            sound.sample_rate, sound.pts = 48000, written
            for packet in audio.encode(sound):
                box.mux(packet)
            written += 1024
    for stream in (video, audio):
        for packet in stream.encode():
            box.mux(packet)
    box.close()
    return path


@pytest.fixture()
def clips():
    folder = paths.UPLOADS_PATH / "video_test"
    folder.mkdir(parents=True, exist_ok=True)
    a = _clip(folder / "a.mp4", 4, (200, 40, 40))
    b = _clip(folder / "b.mp4", 3, (40, 40, 200), tone=660.0)
    photo = folder / "photo.jpg"
    Image.new("RGB", (600, 900), (30, 150, 60)).save(photo)
    return a, b, photo


def _run(name, args):
    # These tests measure the editing engine itself (exact lengths, named cuts, sound
    # kept). Every film is high-view by default now; the engine is asked for plain.
    if name == "video_edit" and "edit_style" not in args and not args.get("revise_last"):
        args = {**args, "edit_style": "clean"}
    return executor.run_tool(name, args, confirmed=False)


def test_info_then_cut_join_reframe_caption_and_score(clips):
    a, b, photo = clips
    info = _run("video_info", {"paths": [str(a), str(photo)]})
    assert info.success and info.verified
    assert info.data["videos"][0]["duration"] == 4.0 and info.data["videos"][0]["has_audio"]

    cut = _run("video_edit", {"clips": [{"path": str(a), "start": 1, "end": 3}], "name": "trimmed"})
    assert cut.success and cut.verified and cut.data["seconds"] == 2.0
    assert Path(cut.data["local_path"]).exists() and cut.data["mime_type"] == "video/mp4"

    reel = _run("video_edit", {
        "clips": [{"path": str(photo), "seconds": 1}, {"path": str(a)}, {"path": str(b), "end": 2}],
        "aspect": "9:16", "title": "測試標題",
        "captions": [{"text": "第一句字幕", "start": 0, "end": 2}],
        "music": str(b), "music_volume": 0.5, "original_volume": 0.0})
    assert reel.success, reel.summary
    assert reel.data["seconds"] == 7.0 and reel.data["width"] < reel.data["height"]
    assert reel.data["has_audio"] and "剪好了" in reel.summary

    fast = _run("video_edit", {"clips": [{"path": str(a)}], "speed": 2})
    assert fast.success and fast.data["seconds"] == 2.0

    manifest.record([
        {"tool_name": "video_info", "test_name": "test_info_then_cut_join_reframe_caption_and_score",
         "passed": True},
        {"tool_name": "video_edit", "test_name": "test_info_then_cut_join_reframe_caption_and_score",
         "passed": True},
    ])


def test_what_cannot_be_done_is_said(clips, tmp_path):
    a, _b, _photo = clips
    # Any ordinary folder may be read, as with every file tool; a protected one may not.
    (tmp_path / ".ssh").mkdir()
    secret = _clip(tmp_path / ".ssh" / "clip.mp4", 1, (0, 0, 0))
    assert _run("video_edit", {"clips": [{"path": str(secret)}]}).error_type == "no_readable_video"
    assert _run("video_edit", {"clips": [{"path": str(tmp_path / "missing.mp4")}]}).error_type \
        == "no_readable_video"
    assert _run("video_edit", {"clips": [{"path": str(a), "start": 9}]}).error_type == "video_edit_refused"
    assert _run("video_edit", {"clips": [{"path": str(a)}], "speed": 9}).error_type == "video_edit_refused"
    assert _run("video_edit", {"clips": []}).error_type == "no_clips"


def test_the_video_meant_is_found_and_shown(clips):
    a, b, _photo = clips
    found = _run("video_find", {"query": "video_test", "folders": [str(a.parent)]})
    assert found.success and found.verified
    names = [m["name"] for m in found.data["matches"]]
    assert set(names) >= {"a.mp4", "b.mp4"} and found.data["matches"][0]["length"]
    sheet = Path(found.data["local_path"])
    assert sheet.exists() and found.data["mime_type"] == "image/png"
    assert _run("video_find", {"query": "不存在的名字", "folders": [str(a.parent)]}).error_type \
        == "no_video_found"
    manifest.record([{"tool_name": "video_find",
                      "test_name": "test_the_video_meant_is_found_and_shown", "passed": True}])


def test_an_editors_cut_with_effects(clips, monkeypatch):
    a, b, photo = clips
    from app.tools import video as video_tool

    monkeypatch.setattr(video_tool, "_transcriber",
                        lambda words=False: (lambda pcm: [(0.2, 2.5, "大家好，今天去台南。")]))
    r = _run("video_edit", {
        "clips": [{"path": str(photo), "seconds": 2}, {"path": str(a)},
                  {"path": str(b), "end": 2, "speed": 0.5}],
        "aspect": "9:16", "fit": "blur", "transition": "crossfade", "transition_seconds": 0.5,
        "fade_in": 0.5, "fade_out": 0.5, "look": "vintage", "title": "台南",
        "captions": [{"text": "慢動作", "start": 5, "end": 8, "position": "center",
                      "color": "yellow", "box": True, "fade": True}],
        "watermark": str(photo), "auto_captions": True})
    assert r.success, r.summary
    # 2 + 4 + 4 (two seconds at half speed) - 2 crossfades of 0.5 s, plus the photo's half
    # of the crossfade it shares (a photo keeps the seconds it was given, 2026-11-03)
    assert abs(r.data["seconds"] - 9.25) < 0.1 and r.data["width"] < r.data["height"]
    assert r.data["caption_count"] == 2 and "聽出 1 句" in r.summary   # one typed, one heard


def _click_track(path: Path, bpm: float = 120.0, first: float = 0.3, seconds: float = 20.0) -> Path:
    import wave

    sr = 48000
    pcm = np.zeros(int(sr * seconds), np.float32)
    period = 60.0 / bpm
    k = 0
    while first + k * period < seconds - 0.1:
        at = int((first + k * period) * sr)
        pcm[at:at + 800] += np.sin(2 * np.pi * 1000 * np.arange(800) / sr) * np.linspace(1, 0, 800)
        k += 1
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((pcm * 20000).astype("<i2").tobytes())
    return path


def test_the_beat_is_found_where_it_is(tmp_path):
    from app.media import video_analysis

    found = video_analysis.beats(_click_track(tmp_path / "click.wav"))
    assert abs(found["bpm"] - 120) < 1.0
    assert abs(found["beats"][0] - 0.3) < 0.03
    # Twenty beats later it is still on the beat, not drifting.
    assert abs(found["beats"][20] - (0.3 + 20 * 0.5)) < 0.06


def test_an_editors_toolbox(clips, tmp_path):
    a, b, photo = clips
    mixed = _run("video_edit", {
        "clips": [{"path": str(a)}, {"path": str(b)}, {"path": str(a), "end": 2}],
        "transition": "mix", "transition_seconds": 0.5,
        "stickers": [{"emoji": "🎉", "start": 0.2, "end": 2, "animation": "pop"},
                     {"emoji": "⭐", "start": 1, "end": 3, "position": "center", "animation": "spin"}]})
    assert mixed.success, mixed.summary
    assert abs(mixed.data["seconds"] - (4 + 3 + 2 - 2 * 0.5)) < 0.1

    on_beat = _run("video_edit", {"clips": [{"path": str(a)}, {"path": str(b)}],
                                  "music": str(_click_track(tmp_path / "beat.wav")),
                                  "beat_sync": True})
    assert on_beat.success, on_beat.summary
    # 120 BPM: three beats (1.5 s) per cut; four 1.5 s cuts fit in 4 s + 3 s of footage.
    assert on_beat.data["clips_used"] == 4 and abs(on_beat.data["seconds"] - 6.0) < 0.1

    best = _run("video_edit", {"clips": [{"path": str(a)}], "highlight_seconds": 2})
    assert best.success and best.data["seconds"] <= 3.0



def test_transitions_named_in_turn(clips):
    """「轉場用翻頁和縮放輪流」 could only pick one kind for every cut."""
    from app.media import video_effects as fx

    a, b, _photo = clips
    assert [fx.transition_for(["page_turn", "zoom"], i) for i in range(3)] == \
        ["page_turn", "zoom", "page_turn"]
    r = _run("video_edit", {"clips": [{"path": str(a)}, {"path": str(b)}, {"path": str(a)}],
                            "transitions": ["page_turn", "zoom"], "transition_seconds": 0.4})
    assert r.success and abs(r.data["seconds"] - (4 + 3 + 4 - 2 * 0.4)) < 0.1
