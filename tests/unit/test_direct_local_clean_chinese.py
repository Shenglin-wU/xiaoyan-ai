from app.agent import direct_local_tasks


def test_clean_chinese_date_question_is_direct_local():
    env = direct_local_tasks.maybe_handle("今天是幾月幾號？", "clean-date")

    assert env is not None
    assert env["meta"]["reason"] == "direct_date"
    assert env["meta"]["tool_loop"] is False
    assert env["steps"] == []


def test_clean_chinese_xiaoyan_status_is_direct_local(monkeypatch):
    monkeypatch.setattr(direct_local_tasks, "_xiaoyan_status", lambda: {
        "status": "done",
        "friendly_message": "小言目前正常。",
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_xiaoyan_status", "tool_loop": False},
    })

    env = direct_local_tasks.maybe_handle("幫我檢查小言目前狀態", "clean-status")

    assert env is not None
    assert env["meta"]["reason"] == "direct_xiaoyan_status"
    assert env["meta"]["tool_loop"] is False

