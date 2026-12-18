"""Words in edited films, from a frame-by-frame review of two real edits (2026-10-19):
lines that ran over the next scene, lines too long to read big, a made-up title over
the hook found by watching, a hook title that stood still, and a habit applied in
silence."""

from __future__ import annotations

from pathlib import Path

from app.media import motion_graphics as mg
from app.media import video_editor as ve


def test_a_clip_used_whole_ends_where_its_shot_ends():
    # 04.mp4 used whole (no end) for 3.13 s, then 05.mp4: a line at 2.6 s of 04 must
    # know its shot ends 0.53 s later, not never.
    clips = [ve.Clip(Path("04.mp4")), ve.Clip(Path("05.mp4"))]
    at = ve._on_film_clock(clips, [0, 94], [1.0, 1.0], 30, counts=[94, 90])
    (start, shot_end), = at.spans("04.mp4", 2.6)
    assert start == 2.6 and abs(shot_end - 94 / 30) < 0.02
    # A second the film never shows is on screen nowhere.
    assert at.spans("04.mp4", 5.0) == []


def test_an_overlap_ends_the_shot_where_the_next_comes_in():
    clips = [ve.Clip(Path("a.mp4")), ve.Clip(Path("b.mp4"))]
    at = ve._on_film_clock(clips, [0, 75], [1.0, 1.0], 30, counts=[90, 90])
    (_s, shot_end), = at.spans("a.mp4", 1.0)
    assert shot_end == 2.5


def test_the_writers_mark_splits_a_line_into_two_beats():
    cap = ve.Caption("綠衣參賽者／全部看傻", 10.0, 12.6)
    (old, (first, second)), = ve._in_beats([cap])
    assert (first.text, second.text) == ("綠衣參賽者", "全部看傻")
    assert first.start == 10.0 and second.end == 12.6 and first.end == second.start


def test_a_mark_is_never_drawn_and_a_half_width_slash_is_content():
    short = ve.Caption("超好笑／對吧", 0.0, 0.8)          # too short to split
    half = ve.Caption("加 1/2 杯糖", 0.0, 3.0)
    ve._in_beats([short])
    ve._without_break_marks([short, half])
    assert short.text == "超好笑對吧"
    assert half.text == "加 1/2 杯糖"


def test_a_hook_title_keeps_moving_in_its_letters():
    seconds, n = 2.7, 10
    for entrance in mg.HOOK_ENTRANCES:
        moving = [t / 30 for t in range(int(seconds * 30))
                  if mg.hook_title_motion(entrance, t / 30, seconds, n)["lift"]
                  or mg.hook_title_motion(entrance, t / 30, seconds, n)["scale"] != 1.0]
        # It comes in, ripples once in the middle and leaves - not a pop and two still seconds.
        assert moving and min(moving) < 0.3
        assert any(1.0 < t < seconds - 0.5 for t in moving), entrance
        assert max(moving) > seconds - 0.3
    landing = mg.hook_title_motion("drop", 0.05, seconds, n)
    assert landing["reveal"] and landing["reveal"] < n


def test_a_hook_title_is_still_whole_and_readable_once_landed():
    pose = mg.hook_title_motion("rise", 0.9, 2.7, 8)
    assert pose["reveal"] is None and pose["scale"] == 1.0 and pose["alpha"] == 1.0


def test_only_the_owners_title_holds_against_the_watched_hook(monkeypatch):
    from app.agent import turn_context
    from app.tools import video

    turn_context.set_owner_text("把 01 到 06 剪成尾牙精華短影音")
    assert not video._owner_titled({"title": "年度尾牙盛會／精彩精華"})
    turn_context.set_owner_text("剪成短影音，標題用「猛男女僕裝」")
    assert video._owner_titled({"title": "猛男女僕裝"})
    turn_context.set_owner_text("")
    assert video._owner_titled({"title": "直接呼叫工具給的標題"})
    turn_context.set_owner_text("把字幕改大一點")
    assert video._owner_titled({"title": "上次的標題", "revise_last": True})


def test_a_habit_applied_in_silence_reaches_the_reply():
    from app.agent import loop

    note = "照你之前改片的習慣：不要文字：要（要改回來直接說）。"
    steps = [{"tool": "video_edit", "success": True, "owner_note": note}]
    reply = loop._with_owner_notes("影片剪好了，存在下載資料夾。", steps)
    assert reply.endswith(note)
    assert loop._with_owner_notes("照你之前改片的習慣：不要文字：要（要改回來直接說）。剪好了", steps).count(note) == 1


def _chars(text, start=0.0, step=0.2):
    return [(start + i * step, start + (i + 1) * step, ch) for i, ch in enumerate(text)]


def test_a_long_clause_breaks_where_it_reads_best_not_where_the_line_filled():
    # Word ends as a breaker gives them: 在|代書|面前|吵到|要|分手 and 說|要|一起|買|房子.
    words = _chars("在代書面前吵到要分手，") + _chars("說要一起買房子吧。", start=2.4)
    text = mg.joined_text(words)
    cuts = {1, 3, 5, 7, 8, 10, 11, 12, 14, 15, 17, 18}
    chunks = mg.karaoke_chunks(words, max_chars=6, max_gap=0.3, cuts=cuts)
    lines = [c["text"] for c in chunks]
    assert lines[:2] == ["在代書面前", "吵到要分手"], lines
    assert not any(line[:1] in "吧的呢" for line in lines)
    assert text == "".join(lines)
