"""A produced film is near the asked length and changes picture every few seconds.

2026-10-26: 「大約 2 分鐘的橫式影片」 came out 75 s and then 86 s, each picture held 10-15 s."""

from __future__ import annotations

from app.agent import turn_context
from app.media import video_production as vp
from app.tools import video_produce


def _scene(narration, **kw):
    return vp.Scene(narration=narration, picture=kw.pop("picture", "a Taiwanese couple at a sales office"), **kw)


def test_narration_far_shorter_than_asked_is_sent_back_once():
    video_produce._REFUSED_ONCE.clear()
    turn_context.set_owner_text("幫我做一支大約 2 分鐘的橫式影片，主題是買房")
    try:
        scenes = [_scene("第一次買房最怕的就是貸款估太高。")] * 6
        first = video_produce._shorter_than_asked(scenes)
        assert "2 分鐘" in first and "355" in first
        assert video_produce._shorter_than_asked(scenes) == ""          # once only
        video_produce._REFUSED_ONCE.clear()
        long_enough = [_scene("字" * 45)] * 10                            # ~100 s of 120
        assert video_produce._shorter_than_asked(long_enough) == ""
    finally:
        turn_context.set_owner_text("")
        video_produce._REFUSED_ONCE.clear()


def test_no_length_asked_means_no_check():
    video_produce._REFUSED_ONCE.clear()
    turn_context.set_owner_text("幫我做一支買房的短影音")
    try:
        assert video_produce._shorter_than_asked([_scene("很短。")]) == ""
    finally:
        turn_context.set_owner_text("")
    turn_context.set_owner_text("提醒我兩分鐘後關火")
    try:
        assert video_produce._shorter_than_asked([_scene("很短。")]) == ""   # not a film
    finally:
        turn_context.set_owner_text("")


def test_a_long_scene_becomes_shots_and_keeps_every_word():
    narration = ("第一個坑是貸款成數估太高，很多人以為可以貸八成，"
                 "結果銀行只核六成，頭期款瞬間多出好幾十萬，"
                 "所以看房前一定要先跟銀行試算，"
                 "再決定預算上限，這樣才不會簽了約才發現錢不夠。")
    sc = _scene(narration, text="坑一：貸款估太高", effect="zoom_punch", transition="flash")
    shots = video_produce._split_long_scenes([sc, _scene("短短一句。")], limit=24)
    assert 2 <= len(shots) - 1 <= 4
    split = shots[:-1]
    assert "".join(s.narration for s in split) == narration
    assert split[0].text == "坑一：貸款估太高" and all(s.text == "" for s in split[1:])
    assert split[0].transition == "flash" and all(s.transition == "none" for s in split[1:])
    assert len({s.picture for s in split}) == len(split)                 # framed differently
    assert shots[-1].narration == "短短一句。"


def test_no_room_left_keeps_scenes_whole():
    scenes = [_scene("字，" * 30)] * 3
    assert video_produce._split_long_scenes(scenes, limit=3) == scenes
    one_more = video_produce._split_long_scenes(scenes, limit=4)
    assert len(one_more) == 4 and "".join(s.narration for s in one_more) == "字，" * 90


def test_shots_are_about_the_same_length_and_keep_their_subtitle_lines():
    pieces = ["第一個坑是貸款成數估太高，", "很多人以為可以貸八成，", "結果銀行只核六成，",
              "頭期款瞬間多出好幾十萬，", "所以看房前一定要先跟銀行試算，", "再決定預算上限。"]
    shots = video_produce._even_shots(pieces, 3)
    assert "".join(shots) == "".join(pieces) and max(map(len, shots)) - min(map(len, shots)) <= 6
    lines = [p.rstrip("，。") for p in pieces]
    sc = _scene("".join(pieces), caption_lines=lines)
    split = video_produce._split_long_scenes([sc], limit=24)
    assert len(split) == 3 and sum((s.caption_lines for s in split), []) == lines
    assert all(s.caption_lines for s in split)
    off = _scene("".join(pieces), caption_lines=["別的字"])
    assert all(s.caption_lines == [] for s in video_produce._split_long_scenes([off], limit=24))


def test_a_film_about_payments_is_not_a_payment():
    """A house-buying film's narration mentions 付款 and stopped to confirm (2026-10-26)."""
    from app.agent import safety

    call = {"path": r"C:\Users\example\Desktop", "name": "買房三個坑",
            "scenes": [{"narration": "頭期款付款前一定要先試算", "picture": "a couple signing"}],
            "storyboard": [{"kind": "callout", "text": "付款前先看"}]}
    assert safety.evaluate("video_produce", call, allowed_roots=[r"C:\Users\example\Desktop"])["risk"] == "low"
    assert safety.evaluate("file_write", {"path": r"C:\Users\example\Desktop\a.txt", "name": "付款"},
                           allowed_roots=[r"C:\Users\example\Desktop"])["risk"] == "high"


def test_making_a_video_is_not_playing_one():
    from app.agent import target_resolver

    assert target_resolver._infer_task_type("幫我做一支 2 分鐘的影片，主題是買房", {}, "") == "general"
    assert target_resolver._infer_task_type("把這支影片剪成短影音", {}, "") == "general"
    assert target_resolver._infer_task_type("幫我播放周杰倫的影片", {}, "") == "play_media"
    assert target_resolver._infer_task_type("打開youtube 我想看新聞", {}, "youtube") == "play_media"


def test_saving_to_the_desktop_does_not_call_the_document_skill(monkeypatch, tmp_path):
    from app import paths
    from app.skills import runtime

    monkeypatch.setattr(paths, "SKILLS_PATH", tmp_path / "skills")
    assert "document_delivery" not in runtime.context_note("幫我做一支買房影片，存到桌面")
    assert "document_delivery" in runtime.context_note("把剛剛的資料整理成 PDF 給我下載")
