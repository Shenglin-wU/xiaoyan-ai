"""A spoken answer starts sooner (owner, 2026-11-12: 「網頁長任務做完做語音速度」).

The installed records: words arrive 2.0 s after a sentence ends (Gemini's time, while the
other ear had its answer about a second earlier - tests in test_two_ears_hear_better.py),
and an answer that used no tool began to be said 4.3 s after the request though its first
word arrived at 2.6 s: with tools on hand the whole first round was waited for.
"""
from __future__ import annotations

import time

import pytest

from app.agent import freshness, loop, progress_bus
from app.agent.providers.base import ProviderResponse

CHAT = {"freshness": {"tier": freshness.TIER_C}, "intent": "chat_or_unknown"}


def test_a_plain_answer_may_be_started_before_its_round_is_over():
    check = loop._first_round_speech_check(CHAT, memory_before="x")
    assert check is not None
    assert check("別擔心，慢慢來就好。")
    assert check("好的。")                                      # before a tool call: what is happening
    assert check("實價登錄就是政府公開的成交價格資料。")
    assert check("學做簡報可以從這幾步開始。")


@pytest.mark.parametrize("sentence", [
    "已經幫你把音樂關掉了。",            # a tool call may follow in the same round - and fail
    "鬧鐘設定好了。",
    "我記下了。",
    "抱歉，我沒辦法直接撥打電話。",      # a refusal the gates may send back, and the work then done
    "請稍等，我馬上幫你整理報告。",      # a promise
    "Excel 檔已經做好並儲存了。",
    "文章已經成功在 Threads 發布上線了！",
    "要我現在幫你打開嗎？",              # a gate sends this back and the work is then done
    # A second review: the first word list let 29 of 30 done-claims, every refusal and most
    # promises through. Each of these would have been said before the tool ran.
    "已設定明天早上八點的提醒。", "已關閉麥克風。", "音量調小了。", "訊息傳過去囉。", "LINE 已傳送。",
    "這個我幫不上忙。", "我沒有這個功能。", "我來看看。", "讓我查一下。", "稍等，馬上處理。",
    "你今天有三個行程。", "現在是下午三點。", "台北 25 度，晴天。", "你的押金是兩萬元。",
])
def test_what_could_turn_out_untrue_is_not_said_ahead(sentence):
    assert not loop._first_round_speech_check(CHAT, memory_before="x")(sentence)


@pytest.mark.parametrize("profile,why", [
    ({"freshness": {"tier": freshness.TIER_A}}, "live facts: the answer must come from a lookup"),
    ({"freshness": {"tier": freshness.TIER_B}}, "may need a lookup"),
    ({}, "the tier is not known"),
    ({"freshness": {"tier": freshness.TIER_C}, "requested_actions": ["publish"]}, "a post: its gate decides"),
])
def test_a_turn_whose_first_words_may_not_stand_waits_for_the_round(profile, why):
    assert loop._first_round_speech_check(profile, memory_before="x") is None, why


def test_a_request_to_make_something_waits_for_the_round():
    from app.agent import latency_policy

    making = next(iter(latency_policy._LONG_WRITING_INTENTS))
    profile = {"freshness": {"tier": freshness.TIER_C}, "intent": making}
    assert loop._first_round_speech_check(profile, memory_before="x") is None


class _Emitter:
    def __init__(self):
        self.events = []

    def emit(self, event_type, message=None, tool=None, data=None):
        self.events.append({"event": event_type, "at": time.monotonic(), "data": data})


def test_the_first_sentence_goes_out_while_the_rest_is_still_being_written():
    em = _Emitter()
    done = {}

    class _Stream:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            for piece in ["別擔心，", "慢慢來就好。", "晚點要不要放點輕音樂？"]:
                on_delta(piece)
                time.sleep(0.15)
            done["at"] = time.monotonic()
            return ProviderResponse(text="別擔心，慢慢來就好。晚點要不要放點輕音樂？")

    loop._generate_with_heartbeat(_Stream(), [], [{"name": "weather"}], em,
                                  may_say_early=loop._first_round_speech_check(CHAT, "x"))

    previews = [e for e in em.events if e["event"] == progress_bus.SPEAKING_PREVIEW]
    assert previews and previews[0]["data"]["text"] == "別擔心，慢慢來就好。"
    assert previews[0]["at"] < done["at"] - 0.1                 # said before the round was over


def test_a_first_sentence_that_claims_work_is_held_back_in_the_stream():
    em = _Emitter()

    class _Stream:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            on_delta("已經幫你把音樂關掉了。")
            return ProviderResponse(text="已經幫你把音樂關掉了。")

    loop._generate_with_heartbeat(_Stream(), [], [{"name": "system_set_audio"}], em,
                                  may_say_early=loop._first_round_speech_check(CHAT, "x"))
    assert not [e for e in em.events if e["event"] == progress_bus.SPEAKING_PREVIEW]
