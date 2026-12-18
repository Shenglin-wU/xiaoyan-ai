"""「我還沒說完他就切斷」.

「FRIDAY 幫我重新播放搖滾一點的音樂」 was cut by the voice detector after 重新. The
first half was sent as its own command (「幫我重新」, answered with 「你想重新做哪一
項？」) and the rest arrived a moment later as a second one.
"""
from __future__ import annotations

from app.orb import voice_native as V


def test_a_word_that_cannot_end_a_sentence_holds_it():
    for half in ("幫我重新", "我要", "順便", "麻煩", "能不能", "幫我把今天的股票狀況"):
        assert V._unfinished_sentence(half) is True, half


def test_a_whole_command_is_not_held():
    for whole in ("幫我重新播放搖滾一點的音樂", "換一首歌", "待機", "停",
                  "幫我查今天的天氣", "打開 YouTube"):
        assert V._unfinished_sentence(whole) is False, whole
