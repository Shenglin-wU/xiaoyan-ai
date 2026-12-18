"""「幫我播放工作音樂吧 我現在很躁鬱」 searched YouTube for the whole sentence and the reply
named it as a song (installed log, 2026-11-05). Owner: 「使用者不一定用我這種打字方式」 -
the mood can come first, last, after a comma, a space or nothing at all. What to play is
searched; how the owner feels is not, and does not make the sentence two requests."""

from __future__ import annotations

import pytest

from app.agent import aside, claim_gate
from app.agent.skills import youtube_play as yt

SAID = [
    ("幫我播放工作音樂吧 我現在很躁鬱", "工作音樂"),
    ("我現在很躁鬱 幫我播放工作音樂", "工作音樂"),
    ("我現在很躁鬱，幫我放工作音樂", "工作音樂"),
    ("播放工作音樂我現在很躁鬱", "工作音樂"),
    ("躁鬱中 播工作音樂", "工作音樂"),
    ("好煩喔 放點音樂", "音樂"),
    ("心情不好想聽歌", "歌"),
    ("放首歌給我聽 今天好累", "歌"),
    ("今天好累喔，來點輕音樂", "輕音樂"),
    ("我壓力好大 想聽點放鬆的音樂", "放鬆的音樂"),
    ("可以幫我放個工作音樂嗎 心情很差", "工作音樂"),
    ("幫我播一下專心的音樂，我要趕報告", "專心的音樂"),
    ("我要讀書 播放讀書音樂", "讀書音樂"),
    ("唉 播放音樂", "音樂"),
    ("播放五月天的歌 我好想哭", "五月天的歌"),
    ("來點音樂吧", "音樂"),
    ("我想聽歌 好累", "歌"),
    ("放點輕鬆的音樂 謝謝", "輕鬆的音樂"),
    ("播放熱血音樂吧", "熱血音樂"),
]


@pytest.mark.parametrize("sentence, query", SAID)
def test_what_to_play_is_found_however_it_is_said(sentence, query):
    assert yt.build_target(sentence)["query"] == query
    assert claim_gate.skill_may_claim("youtube_play", sentence)


@pytest.mark.parametrize("sentence, query", [
    # An artist and a song title stay whole: the part before the space is not a kind of music.
    ("幫我播放周杰倫 我很忙", "周杰倫 我很忙"),
    # A purpose that is part of the request stays.
    ("播放lofi 音樂 讀書用", "lofi 音樂 讀書用"),
    ("幫我開啟 YouTube 播放工作音樂", "工作音樂"),
])
def test_a_title_or_purpose_is_kept(sentence, query):
    assert yt.build_target(sentence)["query"] == query


@pytest.mark.parametrize("clause", ["我現在很躁鬱", "好煩喔", "今天好累", "唉", "謝謝", "我要趕報告", "心情很差"])
def test_a_mood_is_an_aside(clause):
    assert aside.is_aside(clause)


@pytest.mark.parametrize("clause", ["心情不好怎麼辦", "幫我查壓力鍋", "累積點數", "放點音樂",
                                    "提醒我十點睡覺", "好累要不要休息", "麻煩幫我開燈"])
def test_a_request_or_question_is_not(clause):
    assert not aside.is_aside(clause)


def test_a_mood_does_not_make_two_requests_but_a_second_request_still_does():
    assert claim_gate.may_claim("好累喔，提醒我十點睡覺")
    assert not claim_gate.may_claim("播周杰倫的稻香，然後提醒我十點睡覺")
    assert not claim_gate.may_claim("心情不好怎麼辦，播點音樂")


def test_the_reply_names_what_is_playing(monkeypatch):
    from app.agent import executor
    from app.tools.results import ToolResult

    monkeypatch.setattr(executor, "run_tool", lambda *a, **k: ToolResult(
        success=True, executed=True, verified=True, summary="opened", data={}))
    env = yt._navigate_and_reply("https://www.youtube.com/watch?v=x", "play_first", "工作音樂",
                                 {"picked": True, "title": "Deep Focus 3 Hours"}, "")
    msg = env["friendly_message"]
    assert "Deep Focus 3 Hours" in msg and "放了「Deep Focus 3 Hours」" in msg
