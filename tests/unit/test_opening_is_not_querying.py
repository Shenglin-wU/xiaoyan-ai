"""「幫我打開內政部實價登錄網站」 was answered with a report about a query nobody made.

Three faults in one reply, seen on the real machine:

  「我已鎖定該頁…但 、UIA、Vision 都沒有可靠辨識到 的查詢欄位」

The message named three internal perception backends; the jargon filter then
removed 「DOM」, leaving 「但 、UIA」, and an empty location left 「辨識到 的查詢欄位」.
A half-scrubbed template reads worse than plain words. And the query form agent
should never have run: opening a site and querying it are different requests.

The reply also carried 「（更正：我其實沒有真的播出來…）」 — the music guard fired on
「已切換到 openai」, because 切換 was listed as a playback verb on its own.
"""
from __future__ import annotations

from app.agent import completion_claim, router


def test_opening_a_site_is_not_a_query():
    for message in ("幫我打開內政部實價登錄網站", "打開實價登錄", "開啟 591"):
        assert router._asks_only_to_open(message) is True, message


def test_asking_for_data_is_a_query():
    for message in ("幫我查楊梅中正路的實價登錄", "幫我打開實價登錄查中正路行情",
                    "打開實價登錄看看成交價"):
        assert router._asks_only_to_open(message) is False, message


def test_switching_something_is_not_playing_music():
    """「已切換到 openai」 and 「我幫你切換到另一個分頁」 both matched, so a browser answer
    came back with a correction about music appended to it."""
    for text in ("原本的 AI 大腦暫時無法連線，已切換到 openai。",
                 "我幫你切換到另一個分頁",
                 "已經幫你切換到設定頁"):
        assert completion_claim.claims_playing(text) is False, text


def test_real_playback_claims_are_still_caught():
    for text in ("我現在就為您播放輕快的背景音樂", "已經幫你換成周杰倫的歌",
                 "馬上幫你切換音樂", "我馬上為您播放"):
        assert completion_claim.claims_playing(text) is True, text


def test_the_message_holds_no_internal_backend_names():
    import inspect

    from app.agent import router_real_price

    source = inspect.getsource(router._resolve_real_price_reply) if hasattr(
        router, "_resolve_real_price_reply") else ""
    if not source:
        # The real-price reply moved out of router.py into its own module.
        source = inspect.getsource(router_real_price)
    start = source.index("form_fields_not_detected")
    body = source[start:start + 700]
    assert "DOM、UIA、Vision" not in body
