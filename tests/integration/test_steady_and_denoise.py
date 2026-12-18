"""防手震 and 降噪 through the real video_edit tool, on footage made here.

Owner, 2026-11-15: 「防手震、降噪幫我做」. The footage is synthetic so the answer is known:
a textured scene filmed through a window that is jerked a few pixels every frame (the
hand) while it pans slowly (the camera move that must stay), and a voice-like tone in
bursts over white noise (the room). Every result is read back from the finished film.
"""
from __future__ import annotations

from pathlib import Path

import av
import cv2
import numpy as np
import pytest

from app import paths
from app.agent import executor
from app.media import denoise, stabilize
from app.media import video_editor as ve

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")

FPS = 25
SIZE = (640, 360)


def _scene(seed: int = 3):
    """A picture with plenty to hold on to: blocks, rings and a little grain."""
    rng = np.random.default_rng(seed)
    img = np.full((560, 900, 3), 90, np.uint8)
    for _ in range(140):
        x, y = int(rng.integers(0, 880)), int(rng.integers(0, 540))
        colour = tuple(int(v) for v in rng.integers(30, 230, 3))
        if rng.random() < 0.5:
            cv2.rectangle(img, (x, y), (x + int(rng.integers(12, 60)), y + int(rng.integers(12, 60))), colour, -1)
        else:
            cv2.circle(img, (x, y), int(rng.integers(6, 28)), colour, 2)
    return img


def _film(path: Path, seconds: float, *, shake: float, pan: float = 0.0, noise: float = 0.0,
          voice: bool = True, steady_tone: bool = False) -> Path:
    """`shake` pixels of jerk a frame, `pan` pixels of steady travel a frame; sound is
    bursts of a voice-like tone over `noise` (or one unbroken tone)."""
    rng = np.random.default_rng(11)
    scene = _scene()
    box = av.open(str(path), "w")
    video = box.add_stream("libx264", rate=FPS)
    video.width, video.height = SIZE
    video.pix_fmt = "yuv420p"
    video.options = {"crf": "18"}
    audio = box.add_stream("aac", rate=48000, layout="stereo")
    n = int(seconds * FPS)
    for i in range(n):
        jx, jy = (rng.normal(0, shake, 2) if shake else (0.0, 0.0))
        x = int(round(100 + pan * i + jx))
        y = int(round(100 + jy))
        frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(scene[y:y + SIZE[1], x:x + SIZE[0]]), format="rgb24")
        frame = frame.reformat(format="yuv420p")
        frame.pts = i
        for packet in video.encode(frame):
            box.mux(packet)
    total = int(seconds * 48000)
    t = np.arange(total, dtype=np.float32) / 48000
    if steady_tone:
        wave = 0.2 * np.sin(2 * np.pi * 440 * t)
    else:
        talking = (np.sin(2 * np.pi * 0.7 * t) > 0.1).astype(np.float32) if voice else 0.0
        wave = 0.25 * talking * (np.sin(2 * np.pi * 190 * t) + 0.5 * np.sin(2 * np.pi * 380 * t)
                                 + 0.3 * np.sin(2 * np.pi * 1300 * t))
        wave = wave + noise * rng.standard_normal(total).astype(np.float32)
    wave = wave.astype(np.float32)
    for s in range(0, total - 1024, 1024):
        piece = wave[s:s + 1024]
        sound = av.AudioFrame.from_ndarray(np.stack([piece, piece]), format="fltp", layout="stereo")
        sound.sample_rate, sound.pts = 48000, s
        for packet in audio.encode(sound):
            box.mux(packet)
    for stream in (video, audio):
        for packet in stream.encode():
            box.mux(packet)
    box.close()
    return path


@pytest.fixture(scope="module")
def footage():
    folder = paths.UPLOADS_PATH / "steady_denoise_test"
    folder.mkdir(parents=True, exist_ok=True)
    return {
        "shaky": _film(folder / "shaky.mp4", 6, shake=4.0, pan=1.0, noise=0.03),
        "still": _film(folder / "still.mp4", 4, shake=0.0, pan=1.0, noise=0.0),
        "tone": _film(folder / "tone.mp4", 4, shake=0.0, steady_tone=True),
    }


def _edit(args):
    return executor.run_tool("video_edit", {"edit_style": "clean", **args}, confirmed=False)


def _levels(path: Path) -> tuple[float, float]:
    sound = np.concatenate(list(ve._audio_chunks(Path(path))), axis=1)
    return denoise._levels(sound, 48000)


def test_the_shake_is_measured_and_a_pan_is_not_shake(footage):
    shaky = stabilize.correction(stabilize.measure(footage["shaky"]))
    still = stabilize.correction(stabilize.measure(footage["still"]))
    assert not shaky.steady_already and shaky.shake > 4 * stabilize.STEADY_BELOW
    assert still.steady_already                      # a steady pan is a camera move, left alone


def test_hand_held_footage_comes_out_steady(footage):
    got = _edit({"clips": [{"path": str(footage["shaky"])}], "stabilize": True, "name": "steadied"})
    assert got.success and got.verified, got.summary
    out = Path(got.data["local_path"])
    before, after = stabilize.shake_of(footage["shaky"]), stabilize.shake_of(out)
    assert after < before * 0.35, (before, after)    # read off the finished film
    assert "防手震" in got.summary and "少了約" in got.summary and "放大" in got.summary
    # The pan is still there: the film travels as far as the footage did.
    travelled = sum(stabilize.measure(out).dx)
    assert abs(travelled) > 0.6 * 1.0 * 6 * FPS
    # And nothing slid in from the edge: the corners of a late frame are picture, not black.
    with av.open(str(out)) as box:
        frames = [f.to_ndarray(format="gray") for f in box.decode(video=0)]
    corners = np.array([[f[2, 2], f[2, -3], f[-3, 2], f[-3, -3]] for f in frames[10:]])
    assert (corners > 20).mean() > 0.97


def test_steady_footage_is_left_alone_and_that_is_said(footage):
    plain = _edit({"clips": [{"path": str(footage["still"])}], "name": "plain"})
    asked = _edit({"clips": [{"path": str(footage["still"])}], "stabilize": True, "name": "asked"})
    assert asked.success and "本來就很穩" in asked.summary
    with av.open(plain.data["local_path"]) as a, av.open(asked.data["local_path"]) as b:
        fa = next(a.decode(video=0)).to_ndarray(format="gray").astype(int)
        fb = next(b.decode(video=0)).to_ndarray(format="gray").astype(int)
    assert np.abs(fa - fb).mean() < 1.0              # not enlarged, not moved


def test_the_room_is_turned_down_and_the_voice_is_not(footage):
    plain = _edit({"clips": [{"path": str(footage["shaky"])}], "name": "noisy"})
    clean = _edit({"clips": [{"path": str(footage["shaky"])}], "denoise": True, "name": "quiet"})
    assert clean.success and clean.verified, clean.summary
    (floor_a, loud_a), (floor_b, loud_b) = _levels(plain.data["local_path"]), _levels(clean.data["local_path"])
    # The quiet parts fell by 8 dB or more against the voice, which stayed where it was.
    assert (loud_b - floor_b) - (loud_a - floor_a) >= 8.0, ((floor_a, loud_a), (floor_b, loud_b))
    assert abs(loud_b - loud_a) < 2.0
    assert "降噪" in clean.summary and "dB" in clean.summary
    strong = _edit({"clips": [{"path": str(footage["shaky"])}], "denoise": "strong", "name": "quieter"})
    floor_c, loud_c = _levels(strong.data["local_path"])
    assert (loud_c - floor_c) > (loud_b - floor_b) + 2.0


def test_sound_with_no_quiet_parts_is_not_touched_and_that_is_said(footage):
    plain = _edit({"clips": [{"path": str(footage["tone"])}], "name": "tone_plain"})
    asked = _edit({"clips": [{"path": str(footage["tone"])}], "denoise": True, "name": "tone_asked"})
    assert asked.success and "降噪沒有做" in asked.summary and "安靜片段" in asked.summary
    assert abs(_levels(asked.data["local_path"])[1] - _levels(plain.data["local_path"])[1]) < 0.5


def test_both_at_once_with_music_leave_the_music_alone(footage, tmp_path):
    music = tmp_path / "music.wav"
    t = np.arange(48000 * 8, dtype=np.float32) / 48000
    wave = (0.2 * np.sin(2 * np.pi * 262 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 2 * t))).astype(np.float32)
    with av.open(str(music), "w") as box:
        stream = box.add_stream("pcm_s16le", rate=48000, layout="stereo")
        frame = av.AudioFrame.from_ndarray((np.stack([wave, wave]) * 32767).astype(np.int16).T.reshape(1, -1),
                                           format="s16", layout="stereo")
        frame.sample_rate = 48000
        for packet in stream.encode(frame):
            box.mux(packet)
        for packet in stream.encode():
            box.mux(packet)
    got = _edit({"clips": [{"path": str(footage["shaky"])}], "stabilize": True, "denoise": True,
                 "music": str(music), "original_volume": 0.0, "name": "music_only"})
    assert got.success and "降噪沒有做" in got.summary     # the footage's own sound is not in this film
    both = _edit({"clips": [{"path": str(footage["shaky"])}], "stabilize": True, "denoise": True,
                  "music": str(music), "name": "both"})
    assert both.success and "防手震" in both.summary and "降噪：" in both.summary


def test_footage_the_method_cannot_help_is_kept_whole(footage, monkeypatch):
    """A frame full of people moving: the trial shows hardly any gain, so nothing is
    cropped and the reply says why."""
    monkeypatch.setattr(stabilize, "trial", lambda path, steady, start, end, cancelled=None: 0.9 * 1.0)
    monkeypatch.setattr(stabilize, "MIN_GAIN", 0.25)
    real = stabilize.correction

    def shaky_with_known_shake(motion, fps=30.0):
        out = real(motion, fps)
        if not out.steady_already:
            out.shake = 1.0                       # the trial above leaves 90% of it
        return out

    monkeypatch.setattr(stabilize, "correction", shaky_with_known_shake)
    plain = _edit({"clips": [{"path": str(footage["shaky"])}], "name": "kept_plain"})
    asked = _edit({"clips": [{"path": str(footage["shaky"])}], "stabilize": True, "name": "kept_whole"})
    assert asked.success and "保留原畫面" in asked.summary and "沒有裁切" in asked.summary
    with av.open(plain.data["local_path"]) as a, av.open(asked.data["local_path"]) as b:
        fa = next(a.decode(video=0)).to_ndarray(format="gray").astype(int)
        fb = next(b.decode(video=0)).to_ndarray(format="gray").astype(int)
    assert np.abs(fa - fb).mean() < 1.0              # the same picture: not enlarged, not moved


def test_the_words_people_use_bring_the_video_tools():
    from app.agent import tool_selection

    for said in ("這段畫面很晃，幫我防手震", "背景很吵，幫我降噪", "幫我去雜音", "手震太嚴重了"):
        assert tool_selection._WORD_EVIDENCE["video"].search(said), said
    for said in ("幫我查明天天氣", "把音量調小一點"):
        assert not tool_selection._WORD_EVIDENCE["video"].search(said), said
