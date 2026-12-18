"""「字幕只有一種版本嗎？我需要她有智慧，能知道甚麼字幕、特效適合正在剪輯的影片」:
the footage is read first, and its kind and pace choose the subtitles and effects."""

from __future__ import annotations

from pathlib import Path

from app.media import footage_read as fr
from app.media import motion_graphics as mg
from app.media import video_editor as ve


def test_each_kind_of_footage_gets_its_own_dressing():
    talk = fr.recommend({"kind": "talking_head", "energy": "high"})
    assert talk["caption_style"] == "viral" and talk["edit_style"] == "viral"     # the high-view dressing
    assert talk["auto_effects"] == ["zoom_punch"] and talk["caption_position"] == "lower"
    assert talk["caption_font"] == "粗黑" and talk["caption_size"] == "huge"
    calm_talk = fr.recommend({"kind": "talking_head", "energy": "low"})
    assert calm_talk["caption_style"] == "highlight" and not calm_talk["auto_effects"]
    music = fr.recommend({"kind": "montage", "energy": "high"})
    # A montage cuts like the high-view videos it imitates: mostly hard cuts, a simple
    # transition at some changes of scene, no flash added on its own.
    assert not music["auto_effects"] and "none" in music["transitions"]
    assert not set(music["transitions"]) & {"flash", "rgb_glitch", "swirl", "pixelize", "blinds", "burn"}
    scenery = fr.recommend({"kind": "scenic", "energy": "low"})
    assert not scenery["auto_effects"] and set(scenery["transitions"]) <= {"crossfade", "blur", "fade_black"}
    styles = {fr.recommend({"kind": k, "energy": "medium"})["caption_style"] for k in fr.KINDS}
    assert len(styles) >= 3                                      # not one subtitle look for everything
    assert "對著鏡頭講話" in talk["reason"] and "插圖" in talk["reason"]
    assert fr.recommend({"kind": "scenic", "energy": "low"})["edit_style"] == "clean"


def test_keywords_are_the_words_a_viewer_should_catch():
    def picked(text):
        return [text[a:b] for a, b in fr.key_spans(text)]

    assert picked("超實用的方法") == ["超實用"]
    assert picked("最重要的是") == ["最重要"]
    assert picked("電腦就會快三倍") == ["三倍"]
    assert picked("第一步一定要") == ["第一步", "一定要"]
    assert picked("今天教你一個") == [] and picked("大家好") == []


def test_stress_moments_are_found_spaced_and_rationed():
    words = [(0.5, 0.8, "大家"), (2.0, 2.3, "最"), (2.3, 2.6, "重要"), (2.7, 3.0, "的"),
             (5.0, 5.3, "千萬"), (12.0, 12.3, "三倍"), (20.0, 20.3, "好")]
    loud = {2.0: 0.4, 5.0: 0.1, 12.0: 0.1}
    moments = fr.emphasis(words, lambda a, b: loud.get(a, 0.1), total=24)
    assert moments == sorted(moments) and 2.0 in moments
    assert all(b - a >= 6 for a, b in zip(moments, moments[1:]))
    assert len(moments) <= 3
    assert fr.emphasis([(1.5, 2.0, "你好"), (4.0, 4.5, "再見")], None, total=10) == []   # nothing stressed


def test_a_lone_character_joins_the_chunk_before():
    words = [(0.0, 0.3, "電腦"), (0.3, 0.6, "就會"), (0.6, 0.9, "快三"), (0.9, 1.1, "倍")]
    chunks = mg.karaoke_chunks(words, max_chars=6)
    assert [c["text"] for c in chunks] == ["電腦就會快三倍"]


def test_pop_subtitles_bounce_in_and_typewriter_writes_out():
    pop = ve.Caption("超實用的方法", 1.0, 2.0, anim="pop")
    scales = [ve._caption_pose(pop, 1.0 + d)[0] for d in (0.0, 0.05, 0.1, 0.15, 0.3)]
    assert scales[0] < 0.7 and max(scales) > 1.0 and scales[-1] == 1.0
    tw = ve.Caption("一二三四五六七八九十", 0.0, 3.0, anim="typewriter")
    assert ve._caption_pose(tw, 0.1)[1] == 2 and ve._caption_pose(tw, 2.0)[1] is None


def test_styled_subtitles_follow_the_chosen_style():
    words = [(0.0, 0.3, "超"), (0.3, 0.6, "實用"), (0.6, 0.9, "的"), (0.9, 1.2, "方法"),
             (1.6, 1.9, "第一"), (1.9, 2.2, "步"), (2.2, 2.5, "先"), (2.5, 2.8, "備份")]
    look = dict(position="bottom", size="huge", color="white", box=False)
    pop, lines = ve._styled_captions("pop", words, None, look, True, None)
    assert all(c.anim == "pop" for c in pop) and all(len(c.text) <= 7 for c in pop)
    assert any(c.mark for c in pop)
    hl, _ = ve._styled_captions("highlight", words, None, look, False, None)
    assert all(c.anim == "" for c in hl) and len(hl) <= len(pop)
    plain, _ = ve._styled_captions("plain", words, None, look, False, None)
    assert all(c.mark is None for c in plain)


def test_reading_tells_talking_from_music_from_scenery(monkeypatch):
    from app.media import design, video_analysis

    def setup(motion, loud, faces, words):
        monkeypatch.setattr(video_analysis, "frame_scores", lambda p: {
            "duration": 20.0, "motion": [motion] * 20, "loudness": loud, "seconds": 20})
        monkeypatch.setattr(ve, "probe", lambda p: {"kind": "video", "duration": 20.0, "has_audio": True})
        from PIL import Image

        monkeypatch.setattr(fr, "_sample_stills", lambda p, n=6: [Image.new("RGB", (64, 36), (90, 120, 80))] * 4)
        monkeypatch.setattr(design, "faces_in_many", lambda imgs: faces)
        fr._FACE_CACHE.clear()                # the same fake file each time: sample afresh
        return fr.read([Path("a.mp4")], lambda p: words)

    speech = [(i * 0.5, i * 0.5 + 0.4, "字字") for i in range(30)]          # 12 of 20 s, 5 chars/s
    big_face = [[(0.3, 0.2, 0.3, 0.3)]] * 4
    assert setup(2.0, [0.2] * 20, big_face, speech)["kind"] == "talking_head"
    assert setup(12.0, [0.2] * 20, [[]] * 4, speech)["kind"] == "narrated"
    music = setup(18.0, [0.3, 0.1] * 10, [[]] * 4, [])
    assert music["kind"] == "montage" and music["energy"] == "high"
    assert setup(2.0, [0.1] * 20, [[]] * 4, [])["kind"] == "scenic"
    # No speech engine: a face filling the frame over sound is still someone talking.
    assert setup(2.0, [0.3, 0.05] * 10, big_face, None)["kind"] == "talking_head"
