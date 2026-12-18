from __future__ import annotations

import json

from app.agent import hearing_check_intent, router
from app.browser import official_page_lock as opl


def _stream_result(message: str, conversation_id: str) -> dict:
    frames = list(router.handle_chat_stream(message, conversation_id))
    payloads = [
        json.loads(frame.removeprefix("data: ").strip())
        for frame in frames
        if frame.startswith("data: ")
    ]
    return next(item["result"] for item in payloads if item.get("event") == "result")


def test_common_hearing_questions_are_local_social_intent():
    for text in (
        "有聽到嗎",
        "你有聽到我說話嗎？",
        "聽得到我嗎",
        "剛剛有沒有聽到我",
    ):
        assert hearing_check_intent.is_hearing_check(text), text


def test_technical_microphone_question_stays_in_diagnostics_route():
    assert not hearing_check_intent.is_hearing_check("麥克風狀態正常嗎")
    assert not hearing_check_intent.is_hearing_check("幫我診斷語音")


def test_hearing_check_never_enters_browser_or_old_task(monkeypatch):
    conv = "hearing-check-after-browser-task"
    opl.lock(conv, "https://lvr.land.moi.gov.tw/")
    monkeypatch.setattr(
        router.loop,
        "run_tool_loop",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("hearing check must not run the agent loop")
        ),
    )

    result = router.handle_chat("有聽到嗎", conv)

    assert result["meta"]["reason"] == "hearing_check"
    assert "聽到了" in result["friendly_message"]
    assert opl.is_locked(conv) is False


def test_stream_hearing_check_matches_plain_route():
    result = _stream_result("你有聽到我說話嗎", "stream-hearing-check")
    assert result["meta"]["reason"] == "hearing_check"
    assert result["meta"]["tool_loop"] is False
