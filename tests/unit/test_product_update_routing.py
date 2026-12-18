from __future__ import annotations

import json

from app.agent import router
from app.browser import official_page_lock as opl


def _stream_result(message: str, conversation_id: str) -> dict:
    frames = list(router.handle_chat_stream(message, conversation_id))
    payloads = [
        json.loads(frame.removeprefix("data: ").strip())
        for frame in frames
        if frame.startswith("data: ")
    ]
    return next(item["result"] for item in payloads if item.get("event") == "result")


def test_bare_update_does_not_continue_old_real_price_task(monkeypatch):
    conv = "product-update-after-real-price"
    opl.lock(conv, "https://lvr.land.moi.gov.tw/")
    monkeypatch.setattr(
        "app.browser.real_price_agent.run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("real-price agent must not run")
        ),
    )

    result = router.handle_chat("更新", conv)

    assert result["meta"]["reason"] == "product_update_clarify"
    assert "更新什麼" in result["friendly_message"]
    assert opl.is_locked(conv) is False


def test_explicit_xiaoyan_update_routes_to_desktop_update_action(monkeypatch):
    monkeypatch.setattr(
        "app.browser.real_price_agent.run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("real-price agent must not run")
        ),
    )

    result = router.handle_chat("更新小言", "explicit-product-update")

    assert result["meta"]["reason"] == "product_update_install"
    assert result["meta"]["product_update_action"] == "install"
    assert result["meta"]["tool_loop"] is False


def test_stream_update_routing_matches_plain_route():
    result = _stream_result("更新", "stream-product-update")
    assert result["meta"]["reason"] == "product_update_clarify"
    assert "更新什麼" in result["friendly_message"]


# 「檢查一下自己是不是最新的」 asked about 小言 itself and was answered with 桃園 news.
def test_asking_whether_it_is_itself_the_latest_checks_for_an_update():
    from app.agent import product_update_intent as pu

    for text in ("檢查一下自己是不是最新的", "你是最新版嗎", "你現在是最新的嗎",
                 "看一下你有沒有更新", "你有新版嗎"):
        assert pu.classify(text) == "check", text
    for text in ("幫我查最新的新聞", "桃園最新動態", "這個檔案是不是最新的",
                 "你覺得這個是不是最新的新聞"):
        assert pu.classify(text) is None, text


def test_the_owners_sentence_reaches_the_update_check_not_the_loop():
    result = router.handle_chat("檢查一下自己是不是最新的", "self-latest-check")
    assert result["meta"]["reason"] == "product_update_check"
    assert result["meta"]["tool_loop"] is False
