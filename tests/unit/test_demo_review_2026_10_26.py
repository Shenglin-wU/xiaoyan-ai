"""What the house-buying demo film showed, frame by frame (2026-10-26)."""

from __future__ import annotations

from app.media import motion_graphics as mg
from app.media import shorts_picker
from app.media import video_production as vp
from app.tools import video_produce


def test_a_short_pause_inside_a_word_does_not_end_the_line():
    text = "假日以及雨天各親自跑一趟確認周邊環境"
    words, at = [], 0.0
    for ch in text:
        if ch == "自":
            at += 0.5                                  # the voice took a breath inside 親自
        words.append((at, at + 0.2, ch))
        at += 0.22
    cuts = frozenset({2, 4, 6, 7, 9, 10, 12, 14, 16})  # Windows: 假日|以及|雨天|各|親自|跑|一趟|確認|周邊|環境
    lines = [c["text"] for c in mg.karaoke_chunks(words, max_chars=9, max_gap=0.3, cuts=cuts)]
    assert not any(line.endswith("親") for line in lines) and "".join(lines) == text


def test_a_long_pause_still_ends_the_line():
    words = [(0.0, 0.2, "親"), (2.0, 2.2, "自")]
    assert len(mg.karaoke_chunks(words, max_chars=9, max_gap=0.3, cuts=frozenset())) == 2


def test_a_short_never_opens_on_the_last_word_of_the_sentence_before():
    segs = [(100.66, 101.79, "第三個坑"), (101.84, 104.36, "看房時間太單一"), (105.64, 108.49, "白天看房")]
    start, end = shorts_picker._span(segs, 1, 1)
    assert start >= 101.79 and end <= 105.64
    assert shorts_picker._span(segs, 0, 0)[0] == 100.66 - shorts_picker.LEAD_S


def test_people_in_a_chinese_film_are_drawn_taiwanese_from_the_first_word():
    scenes = [vp.Scene(narration="買房是人生大事，第一次買房的人最容易踩坑。", picture="A real estate agent at a desk"),
              vp.Scene(narration="白天看房覺得環境安靜。", picture="A quiet street")]
    style = video_produce._with_place("photorealistic", scenes)
    assert "Taiwan" in style and all(sc.picture.startswith("In Taiwan") for sc in scenes)
    again = video_produce._with_place(style, scenes)                    # a revision: not twice
    assert again == style and scenes[0].picture.count("In Taiwan") == 1
    mixed = [vp.Scene(narration="買房是人生大事，第一次買房的人最容易踩坑。", picture="An agent in an office"),
             vp.Scene(narration="晚上再去看一次。", picture="A quiet street in Taiwan at dusk")]
    video_produce._with_place("", mixed)                                 # one picture named Taiwan
    assert mixed[0].picture.startswith("In Taiwan") and mixed[1].picture == "A quiet street in Taiwan at dusk"
    named = [vp.Scene(narration="東京的街頭非常熱鬧，人來人往的。", picture="A street in Tokyo")]
    assert video_produce._with_place("", named) == "" and named[0].picture == "A street in Tokyo"


def test_a_word_is_never_handed_on_in_halves():
    """要 opens a clause, but 需要 had its 要 handed to the next line."""
    text = "這些額外費用加起來可能就需要多準備幾十萬預算"
    words, at = [], 0.0
    for ch in text:
        words.append((at, at + 0.12, ch))
        at += 0.14
    cuts = frozenset({2, 4, 6, 9, 11, 12, 14, 15, 17, 20})
    lines = [c["text"] for c in mg.karaoke_chunks(words, max_chars=6, max_gap=0.3, cuts=cuts)]
    assert "".join(lines) == text
    ends = set()
    for line in lines[:-1]:
        ends.add(sum(len(x) for x in lines[:lines.index(line) + 1]))
    assert ends <= cuts


def test_subtitle_lines_use_the_model_reading_when_it_keeps_every_character(monkeypatch, tmp_path):
    from app import paths
    from app.media import zh_words

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    zh_words._READ.clear()
    asked = []
    monkeypatch.setattr(zh_words, "_read_by_model", lambda t: asked.append(t) or frozenset({2, 3, 5}))
    assert zh_words.subtitle_boundaries("臨時補不出現金") == frozenset({2, 3, 5})
    zh_words._READ.clear()
    assert zh_words.subtitle_boundaries("臨時補不出現金") == frozenset({2, 3, 5})   # from disk
    assert len(asked) == 1
    zh_words._READ.clear()
    monkeypatch.setattr(zh_words, "_read_by_model", lambda t: None)
    monkeypatch.setattr(zh_words, "boundaries", lambda t: frozenset({1}))
    assert zh_words.subtitle_boundaries("另一句話") == frozenset({1})                  # Windows' breaker


def test_nothing_behind_the_words_unless_the_owner_asks():
    from app.media import design

    assert design.without_backing("accent", False) == "outline"
    assert design.without_backing("box", False) == "outline"
    assert design.without_backing("shadow", False) == "shadow"
    assert design.without_backing("accent", True) == "accent"
    assert design.owner_asked_for_backing("字幕要加黑底比較清楚")
    assert not design.owner_asked_for_backing("幫我做一支買房影片")
    assert not design.owner_asked_for_backing("字幕不要底色")


def test_a_paused_key_is_named_not_mistaken_for_a_busy_minute():
    from app.agent import router
    from app.agent.providers import gemini

    body = '{"error": {"code": 429, "message": "Your project has exceeded its monthly spending cap. Please go to AI Studio"}}'
    assert gemini.spend_cap_reached(body) and not gemini.spend_cap_reached("Please retry in 35s")

    class Refused(Exception):
        code = 429

    out = router._run_loop_safely(lambda: (_ for _ in ()).throw(Refused(body)), "cap")
    assert "花費" in out["friendly_message"] and "ai.studio/spend" in out["friendly_message"]


def test_narration_far_longer_than_asked_is_sent_back_once():
    from app.agent import turn_context

    video_produce._REFUSED_ONCE.clear()
    turn_context.set_owner_text("幫我做一支大約 2 分鐘的橫式影片")
    try:
        long = [vp.Scene(narration="字" * 60, picture="x")] * 20            # 1200 字 ≈ 4.4 分鐘
        said = video_produce._shorter_than_asked(long)
        assert "太長" in said and "355" in said
        video_produce._REFUSED_ONCE.clear()
        about_right = [vp.Scene(narration="字" * 40, picture="x")] * 10     # 400 字 ≈ 2 分鐘
        assert video_produce._shorter_than_asked(about_right) == ""
    finally:
        turn_context.set_owner_text("")
        video_produce._REFUSED_ONCE.clear()


def test_render_time_is_given_back_to_the_turn():
    from app.agent import loop

    assert {"video_produce", "video_edit", "video_shorts"} <= loop._LONG_MAKING_TOOLS


def test_film_subtitles_start_when_their_first_word_is_said():
    words = [(1.0, 1.2, "很"), (1.2, 1.4, "多"), (1.4, 1.6, "人"), (2.5, 2.7, "以"), (2.7, 2.9, "為，"),
             (3.0, 3.2, "存"), (3.2, 3.4, "夠。")]
    lines = vp.timed_captions("很多人以為，存夠。", 0.8, 3.0, 8, ["很多人", "以為", "存夠"], words=words)
    assert [round(a, 1) for a, _b, _t in lines] == [1.0, 2.5, 3.0]
    even = vp.timed_captions("很多人以為，存夠。", 0.8, 3.0, 8, ["很多人", "以為", "存夠"])
    assert even[0][0] == 0.8                                      # no words: shared out as before
    assert vp.sentences_of(words) == [(1.0, 3.4, "很多人以為存夠")]


def test_a_film_we_narrated_keeps_its_own_transcript(tmp_path, monkeypatch):
    from app import paths
    from app.media import video_transcript as vt

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    film = tmp_path / "film.mp4"
    film.write_bytes(b"x")
    vt.remember(film, [(1.0, 1.2, "買"), (1.2, 1.4, "房。"), (2.0, 2.2, "好"), (2.2, 2.4, "嗎？")], 3.0, "narration")
    known = vt.cached(film)
    assert known["ok"] and [s[2] for s in known["segments"]] == ["買房", "好嗎"]


def test_a_revision_can_take_the_title_and_storyboard_away():
    assert "title" in video_produce._CLEARABLE and "storyboard" in video_produce._CLEARABLE


def test_shorts_do_not_replay_a_line_as_a_cold_open():
    import inspect

    from app.tools import video_shorts

    assert '"hook": False' in inspect.getsource(video_shorts)


def test_a_reasoning_word_inside_chinese_narration_is_not_spoken():
    assert video_produce._without_leaked_words("家庭總收入的三分之 think 一以內。") == "家庭總收入的三分之一以內。"
    assert video_produce._without_leaked_words("新的 iPhone 很貴") == "新的 iPhone 很貴"
    assert video_produce._without_leaked_words("I think so") == "I think so"
    sc, _missing = video_produce._scene_from({"narration": "最好控制在三分之 think 一以內", "picture": "x"}, {})
    assert "think" not in sc.narration


def test_too_short_then_too_long_is_sent_back_both_times():
    from app.agent import turn_context

    video_produce._REFUSED_ONCE.clear()
    turn_context.set_owner_text("幫我做一支大約 2 分鐘的橫式影片")
    try:
        short = [vp.Scene(narration="字" * 20, picture="x")] * 6
        long = [vp.Scene(narration="字" * 60, picture="x")] * 20
        assert "只有" in video_produce._shorter_than_asked(short)
        assert "太長" in video_produce._shorter_than_asked(long)
        assert video_produce._shorter_than_asked(long) == ""            # each way once
    finally:
        turn_context.set_owner_text("")
        video_produce._REFUSED_ONCE.clear()


def test_a_sign_in_the_picture_is_not_a_subtitle():
    from app.media import burned_text

    assert not burned_text._band_with_text(["HOME LOAN EVALUATION"])
    assert burned_text._band_with_text(["They said they would buy it"])
    assert burned_text._band_with_text(["第一次買房最容易"])


def test_a_film_we_made_says_whether_it_burned_its_words(tmp_path, monkeypatch):
    from app import paths
    from app.media import burned_text
    from app.media import video_transcript as vt

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    film = tmp_path / "clean.mp4"
    film.write_bytes(b"x")
    vt.remember(film, [(1.0, 1.2, "買"), (1.2, 1.4, "房。")], 3.0, "narration", burned_captions=False)
    assert burned_text.has_burned_subtitles(film, read=lambda p: ["第一次買房最容易"]) is False
