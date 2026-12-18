from __future__ import annotations

from app.agent import standby_intent as S


def test_standby_positive():
    for t in ["待機", "先待機", "進入待機", "休息", "先休息", "安靜", "先不用", "沒事了",
              "晚安", "bye", "掰掰", "Daiji", "dai ji", "taiji"]:
        assert S.is_standby(t), t


def test_standby_negative_tasks_and_long():
    for t in ["幫我整理資料", "打開瀏覽器", "幫我排程明天提醒", "幫我寫一篇貼文",
              "我不是要待機，我是要你幫我查資料"]:
        assert not S.is_standby(t), t
    assert not S.is_standby("")
    assert not S.is_standby("我最近心情不太好但還是要繼續工作")


def test_reply_shape():
    assert "待機" in S.reply()
    r = S.reply("老闆")
    assert "老闆" in r and "待機" in r


def test_router_standby_no_llm(monkeypatch):
    from app.agent import router

    called = {"loop": False}

    def boom(*a, **k):
        called["loop"] = True
        raise AssertionError("agent loop should NOT run for a standby command")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)

    env = router.handle_chat("待機", conversation_id="standby-test")
    assert env["meta"]["reason"] == "standby"
    assert env["meta"]["enter_standby"] is True
    # No canned sentence any more (the owner asked for varied, humorous lines);
    # with the model stubbed out the reply is one of the local standby lines.
    from app.agent import quick_line
    assert env["friendly_message"] in quick_line.LOCAL_LINES[quick_line.STANDBY]
    assert called["loop"] is False
