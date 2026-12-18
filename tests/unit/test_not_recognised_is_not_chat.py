"""Whatever no rule recognised was treated as chat, and chat gets no tools.

A sweep of ordinary requests found 22 of 37 handed zero tools that way. 小言 could
only answer 電腦沒聲音 or 附近有加油站嗎 from memory, and 幫我做一份報價單 with
instructions for the user to do it themselves. The project's own rule says a
fall-through may never decide what a turn IS; this was the largest instance of it.
Only a positive sign of conversation withdraws the tools now.
"""
from __future__ import annotations

import pytest

from app.agent import task_semantics, tool_access_policy, understanding

NEEDS = [
    "我的電腦很慢怎麼辦", "電腦沒聲音", "WiFi 一直斷線", "印表機不能印",
    "幫我看看 C 槽還剩多少空間", "這個錯誤碼是什麼意思 0x80070005", "幫我把手機照片傳到電腦",
    "這張照片太大了 寄不出去", "幫我把這三張圖合成一張", "幫我生成一個 QR code 連到官網",
    "幫我做一張生日邀請卡", "影片太大傳不上 LINE", "附近有加油站嗎", "報稅要準備什麼",
    "高鐵明天早上台北到台中還有票嗎", "幫我做一份報價單", "幫我記帳 午餐 120",
    "我老闆要我明天交月報 我不知道怎麼做", "我的 Gmail 滿了", "我想把舊照片變清楚",
    "你覺得我今天穿什麼好",
]
SMALL_TALK = [
    # 「你覺得我今天穿什麼好」 used to be here. Given no tools, the reply said it could not
    # check the weather: what to wear today depends on today, so it is work now.
    "你好", "早安", "謝謝", "謝謝你的幫忙", "講個笑話", "你覺得我穿藍色好看嗎",
    "你好，今天過得如何？", "你最近好嗎", "幫我寫一封信", "幫我寫一封請假信",
    "ChatGPT 是什麼？", "有聽到我說話嗎？",
]


def _mode(message: str) -> str:
    u = understanding.understand(message, {})
    u.setdefault("original_text", message)
    return tool_access_policy.decide(u)["mode"]


@pytest.mark.parametrize("message", NEEDS)
def test_a_need_nothing_recognised_still_gets_the_tools(message):
    assert _mode(message) != "conversation_only", message


@pytest.mark.parametrize("message", SMALL_TALK)
def test_conversation_is_recognised_positively(message):
    assert task_semantics.is_small_talk(message), message
    assert _mode(message) == "conversation_only", message


@pytest.mark.parametrize("message", ["0x80070005 是什麼", "幫我寫一個 Python 程式", ""])
def test_not_small_talk(message):
    assert not task_semantics.is_small_talk(message), message
