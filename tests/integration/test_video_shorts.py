"""video_shorts cuts one long talk into several finished shorts, through the real executor.

Hearing and the model's proposals are scripted (no Whisper or network in tests); everything
after that is real: the proposals held to sentences, each short rendered by video_edit
(high-view dressing, title, cover), the posts file written beside them."""

from __future__ import annotations

import json

import av
import pytest

from app import paths
from app.agent import executor
from app.media import shorts_picker
from app.tools import manifest

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")

SEGMENTS = [(i * 4.0, i * 4.0 + 3.6, f"第{i + 1}句：房子買在哪裡最划算，我們來看數字。") for i in range(40)]


def _hearing(words=False):
    def hear(_wav):
        return {"ok": True, "segments": list(SEGMENTS),
                "words": [(s, e, t) for s, e, t in SEGMENTS] if words else []}
    return hear


def test_a_long_talk_becomes_several_shorts_with_posts(monkeypatch):
    from app.tools import video as video_tool

    monkeypatch.setattr(video_tool, "_transcriber", _hearing)
    answer = {"clips": [
        {"from": 2, "to": 6, "score": 0.92, "hook": "買房前先看這個數字", "why": "開頭就有數字",
         "posts": {"抖音": "買房前一定要知道 #買房", "IG": "存起來 #房市", "YouTube Shorts": "看完再出價"}},
        {"from": 20, "to": 25, "score": 0.81, "hook": "這區房價會漲嗎", "why": "提問開場",
         "posts": {"抖音": "你覺得呢 #房價"}},
    ]}
    monkeypatch.setattr(shorts_picker, "_ask_model", lambda prompt: json.dumps(answer, ensure_ascii=False))
    folder = paths.UPLOADS_PATH / "video_shorts"
    folder.mkdir(parents=True, exist_ok=True)
    talk = _clip(folder / "long_talk.mp4", 160, (70, 90, 120))

    r = executor.run_tool("video_shorts", {"path": str(talk), "count": 2}, confirmed=False)
    assert r.success and r.verified, r.error_message
    shorts = r.data["shorts"]
    assert len(shorts) == 2 and [s["hook"] for s in shorts] == ["買房前先看這個數字", "這區房價會漲嗎"]
    for s in shorts:
        with av.open(s["file"]) as box:
            seconds = float(box.duration) / 1e6
            stream = box.streams.video[0]
            assert stream.height > stream.width                          # vertical
        assert 12 <= seconds <= 30
    posts = open(r.data["posts_file"], encoding="utf-8").read()
    assert "買房前一定要知道" in posts and "【IG】" in posts and "短影音 2" in posts
    assert any(f["mime_type"] == "image/png" for f in r.data["extra_files"])   # covers came along
    manifest.record([{"tool_name": "video_shorts",
                      "test_name": "test_a_long_talk_becomes_several_shorts_with_posts", "passed": True}])


def test_subtitle_words_keep_one_colour_unless_asked(tmp_path):
    """Owner, 2026-10-26: 「為啥文字一定要設計跳色？…未來生成影片的文字都不要跳色」."""
    from app.media import design
    from app.media import video_editor as ve

    clip = _clip(tmp_path / "a.mp4", 2, (40, 60, 90))
    for asked in (False, True):
        cap = ve.Caption("房貸成數估太高", 0.0, 1.5, mark=(0, 2), mark_box=True)
        plan = ve.Plan(clips=[ve.Clip(clip)], aspect="9:16", captions=[cap], colour_marks=asked)
        ve.edit(plan, tmp_path / f"out_{asked}.mp4")
        assert (cap.mark is not None) == asked and cap.mark_box == asked
    assert not design.owner_asked_for_colour("幫我剪成短影音")
    assert not design.owner_asked_for_colour("字幕不要跳色")
    assert design.owner_asked_for_colour("字幕要卡拉OK那種，一個字一個字亮")


def test_footage_that_already_has_subtitles_gets_no_second_layer(tmp_path):
    """A film with subtitles burned in, cut into shorts, had two layers of words."""
    from PIL import Image, ImageDraw

    from app.media import burned_text, design

    box = av.open(str(tmp_path / "subbed.mp4"), "w")
    vs = box.add_stream("libx264", rate=10)
    vs.width, vs.height, vs.pix_fmt = 1280, 720, "yuv420p"
    font = design.font("黑體", 64)
    for i in range(40):
        img = Image.new("RGB", (1280, 720), (60, 80, 110))
        ImageDraw.Draw(img).text((240, 600), "第一次買房最容易踩的坑", font=font, fill=(255, 255, 255))
        fr = av.VideoFrame.from_image(img).reformat(format="yuv420p")
        fr.pts = i
        for p in vs.encode(fr):
            box.mux(p)
    for p in vs.encode():
        box.mux(p)
    box.close()
    assert burned_text.has_burned_subtitles(tmp_path / "subbed.mp4")
    plain = _clip(tmp_path / "plain.mp4", 3, (60, 80, 110))
    assert not burned_text.has_burned_subtitles(plain)
