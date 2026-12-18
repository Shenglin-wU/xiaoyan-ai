"""Changing any piece of a finished edit, any screen shape, screen recordings and
learned habits - rendered for real through the executor."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import paths
from app.agent import executor
from app.tools import manifest
from tests.integration.test_video_effects_and_production import _ramp_clip

av = pytest.importorskip("av")


@pytest.fixture()
def folder():
    f = paths.UPLOADS_PATH / "video_revise_test"
    f.mkdir(parents=True, exist_ok=True)
    return f


_SAID = ["今天", "教", "你", "整理", "電腦", "第一步", "先", "燒錄", "資料", "最", "重要", "的", "是",
         "千萬", "不要", "跳過", "電腦", "會", "快", "三倍"]


def _hear(monkeypatch):
    from app.media import design
    from app.media import video_transcript as vt
    from app.tools import video as video_tool

    words = [[0.3 + i * 0.42, 0.3 + i * 0.42 + 0.38, w] for i, w in enumerate(_SAID)]
    monkeypatch.setattr(video_tool, "_transcriber", lambda words_=False, **k: (
        lambda wav: {"ok": True, "segments": [[0.3, 9.0, "".join(_SAID)]], "words": words}))
    monkeypatch.setattr(vt, "known_words", lambda p: [tuple(w) for w in words])
    monkeypatch.setattr(design, "faces_in_many", lambda imgs: [[(0.35, 0.2, 0.3, 0.3)]] * len(imgs))
    monkeypatch.setattr(design, "faces_in", lambda img: [])


def _run(args):
    return executor.run_tool("video_edit", args, confirmed=False)


def test_a_finished_edit_is_changed_piece_by_piece(folder, monkeypatch):
    from app.media import edit_taste

    edit_taste.forget()
    _hear(monkeypatch)
    clip = _ramp_clip(folder / "教學.mp4", 10)
    r = _run({"clips": [{"path": str(clip)}], "aspect": "9:16", "edit_style": "viral", "hook": False,
              "loop": False, "cover": False,
              "storyboard": [{"kind": "callout", "at": "最重要", "text": "別跳過！"},
                             {"kind": "counter", "at": "快三倍", "to": 3, "suffix": "倍"}]})
    assert r.success, r.error_message
    assert "要拿掉或改，說號碼就好" in r.summary and "燒錄" in r.summary
    first = [b for b in r.data["beats"]]
    callout_n = 1 + sorted(first, key=lambda b: b["start"]).index(
        next(b for b in first if b["kind"] == "callout"))

    fixed = _run({"revise_last": True, "remove_items": [callout_n],
                  "subtitle_fixes": [{"from": "燒錄", "to": "備份"}]})
    assert fixed.success, fixed.error_message
    kinds = [b["kind"] for b in fixed.data["beats"]]
    assert "callout" not in kinds and "counter" in kinds
    heard = "".join(ln["text"] for ln in fixed.data["heard_lines"])
    assert "備份" in heard and "燒錄" not in heard

    # The same choice twice is learned; the next new video is made that way, and says so.
    _run({"revise_last": True, "caption_look": "underline"})
    second = _run({"revise_last": True, "caption_look": "underline"})
    assert second.success and "記住了你的剪片習慣" in second.summary
    other = _ramp_clip(folder / "另一支.mp4", 6)
    fresh = _run({"clips": [{"path": str(other)}], "aspect": "9:16", "edit_style": "viral", "cover": False})
    assert fresh.success and "照你之前改片的習慣" in fresh.summary and "底線" in fresh.summary

    # An earlier video, named: its own settings come back (the counter, not the new one's).
    back = _run({"video": Path(r.data["path"]).stem.split("_")[0], "title": "改過的標題"})
    assert back.success, back.error_message
    assert "counter" in [b["kind"] for b in back.data["beats"]]
    habits = executor.run_tool("video_habits", {"action": "list"})
    assert habits.success and "底線" in habits.summary
    gone = executor.run_tool("video_habits", {"action": "forget", "key": "caption_look"})
    assert gone.success and "caption_look" not in gone.data["habits"]
    manifest.record([{"tool_name": "video_edit", "test_name": "test_a_finished_edit_is_changed_piece_by_piece",
                      "passed": True},
                     {"tool_name": "video_habits", "test_name": "test_a_finished_edit_is_changed_piece_by_piece",
                      "passed": True}])


@pytest.mark.parametrize("asked, ratio", [("電影寬螢幕", 21 / 9), ("2.35:1", 2.35), ("IG貼文", 0.8)])
def test_any_screen_shape_is_rendered(folder, asked, ratio):
    clip = _ramp_clip(folder / "形狀.mp4", 3)
    r = _run({"clips": [{"path": str(clip)}], "aspect": asked, "title": "形狀測試"})
    assert r.success, r.error_message
    with av.open(r.data["local_path"]) as box:
        v = box.streams.video[0]
        assert abs(v.width / v.height - ratio) < 0.03


def _screen_recording(path: Path) -> Path:
    box = av.open(str(path), "w")
    v = box.add_stream("libx264", rate=25)
    v.width, v.height, v.pix_fmt = 1280, 720, "yuv420p"
    for i in range(25 * 8):
        t = i / 25
        img = Image.new("RGB", (1280, 720), (245, 246, 248))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, 1280, 56), fill=(32, 33, 36))
        for k in range(8):
            d.rectangle((60, 90 + k * 75, 640, 140 + k * 75), fill=(255, 255, 255), outline=(150, 150, 160), width=2)
        if 2 <= t < 6:                                   # a dialog with a field filling up, right side
            d.rectangle((820, 260, 1220, 460), fill=(255, 255, 255), outline=(40, 40, 40), width=3)
            d.rectangle((850, 340, 850 + int((t - 2) * 80), 380), fill=(30, 90, 200))
        frame = av.VideoFrame.from_image(img).reformat(format="yuv420p")
        frame.pts = i
        for pkt in v.encode(frame):
            box.mux(pkt)
    for pkt in v.encode():
        box.mux(pkt)
    box.close()
    return path


def test_a_screen_recording_is_followed_where_things_change(folder):
    clip = _screen_recording(folder / "操作.mp4")
    r = _run({"clips": [{"path": str(clip)}], "aspect": "9:16", "title": "三步完成"})
    assert r.success, r.error_message
    assert "螢幕錄影" in r.summary and r.data["checks"]["follow_zooms"] >= 1
    with av.open(r.data["local_path"]) as box:
        frames = {}
        for i, f in enumerate(box.decode(video=0)):
            if i in (12, 100):
                frames[i] = np.asarray(f.to_image().convert("L"), dtype=np.int16)
    # Zoomed in on the dialog: the middle of the frame differs from the wide view.
    assert np.abs(frames[100] - frames[12]).mean() > 8
