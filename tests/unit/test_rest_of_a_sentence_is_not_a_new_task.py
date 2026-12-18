"""One sentence sent in two pieces keeps its context (owner, 2026-10-15: 「他沒有記住上下文?」).

「幫我在FB發一篇文章」 → 「發布新德」 (running) → 「房地產新聞」 nine seconds later. The second
piece was taken as a new task: the post was stopped and a news list came back.
"""

from __future__ import annotations

import pytest

from app.agent import cancellation, interrupt_controller as ic


@pytest.fixture
def running(monkeypatch):
    monkeypatch.setattr(cancellation, "status", lambda cid: {"state": cancellation.RUNNING,
                                                              "generation": 1})
    monkeypatch.setattr(cancellation, "request_cancel", lambda cid: {"found": True})
    monkeypatch.setattr(cancellation, "note_interrupt", lambda cid, kind: None)
    ic._PENDING_AMEND.clear()
    yield monkeypatch
    ic._PENDING_AMEND.clear()


def _last(monkeypatch, text, age):
    monkeypatch.setattr(ic, "_last_user_message", lambda cid: (text, age))


def test_the_rest_of_the_running_sentence_joins_it(running):
    _last(running, "發布新德", 9.0)
    out = ic.handle("amend-1", "房地產新聞")
    assert out["type"] == ic.AMEND and out["needs_followup_turn"]
    assert out["merged_text"] == "發布新德，房地產新聞"
    # The orb then resends the piece through /api/chat: it is run together, once.
    assert ic.merged_with_running("amend-1", "房地產新聞") == "發布新德，房地產新聞"
    assert ic.merged_with_running("amend-1", "房地產新聞") == "房地產新聞"


def test_a_piece_the_orb_already_joined_is_not_joined_again(running):
    """Installed log, 2026-11-10: the orb's voice path joins a piece said within a few
    seconds onto the sentence still running and sends the two as one. Joined here once
    more, the turn ran 「…是什麼時間，…是什麼時間要價格多少」 - the request twice over."""
    said = "別在那請問成交的時間是什麼時間"
    _last(running, said, 2.0)
    whole = said + "要價格多少"
    out = ic.handle("amend-joined", whole)
    assert out["type"] == ic.AMEND
    assert out["merged_text"] == whole
    assert ic.merged_with_running("amend-joined", whole) == whole
    # A third piece, on its own, is joined to that one sentence - once.
    _last(running, whole, 10.0)
    out = ic.handle("amend-joined", "楊梅區中正路的")
    assert out["merged_text"] == whole + "，楊梅區中正路的"
    # Punctuation the recogniser added does not hide that it is the same beginning.
    _last(running, "幫我看一下，中正路", 2.0)
    assert ic._whole_sentence("幫我看一下，中正路", "幫我看一下中正路的行情") == "幫我看一下中正路的行情"


@pytest.mark.parametrize("text,age", [
    ("房地產新聞", 60.0),              # long after: a new request
    ("幫我查台北天氣", 5.0),           # its own action: a new request
    ("做到哪了？", 5.0),               # a question about progress
])
def test_a_new_request_still_takes_over(running, text, age):
    _last(running, "發布新德", age)
    out = ic.handle("amend-2", text)
    assert out["type"] != ic.AMEND


def test_nothing_pending_leaves_the_message_alone():
    ic._PENDING_AMEND.clear()
    assert ic.merged_with_running("amend-3", "房地產新聞") == "房地產新聞"


def test_one_enter_auto_send_is_gone():
    """Owner, 2026-10-15: one Enter sent half sentences; Enter twice with 注音 again."""
    import inspect

    import app.orb.app as orb

    assert "watch_enter" not in inspect.getsource(orb.ChatPanel)


def test_an_answer_to_xiaoyans_question_is_not_a_news_request(monkeypatch):
    """「幫我在FB發一篇文章」 → 「文章內容或主題？」 → 「房地產新聞」 is the topic."""
    from app.agent import router, router_news

    monkeypatch.setattr(router, "_last_reply_was_a_question", lambda cid, minutes=30: True)
    assert router._answers_xiaoyans_question("post-topic", "房地產新聞")
    assert router_news._resolve_news_list("post-topic", "房地產新聞", {}) is None
    assert not router._answers_xiaoyans_question("post-topic", "打開YouTube"), \
        "a request with its own action keeps the fast routes"


def test_without_a_question_a_news_word_is_still_a_news_request(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(router, "_last_reply_was_a_question", lambda cid, minutes=30: False)
    assert not router._answers_xiaoyans_question("fresh", "房地產新聞")


def test_the_turns_own_saved_message_is_looked_past(monkeypatch):
    """Measured live: the fast route saved 「房地產新聞」 before asking, so the last row
    was the owner's own message and the question above it was missed."""
    import datetime as dt

    from app.agent import router

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    rows = [{"role": "user", "content": "幫我寫一篇文章", "created_at": now},
            {"role": "assistant", "content": "這篇文章的主題是什麼？您給我主題，我馬上動筆。",
             "created_at": now},
            {"role": "user", "content": "房地產新聞", "created_at": now}]
    monkeypatch.setattr(router.database, "recent_messages", lambda cid, limit=3, **k: rows)
    assert router._last_reply_was_a_question("saved-first")
    rows2 = rows[:2] + [{"role": "user", "content": "x", "created_at": now},
                        {"role": "user", "content": "y", "created_at": now}]
    monkeypatch.setattr(router.database, "recent_messages", lambda cid, limit=3, **k: rows2[-3:])
    assert not router._last_reply_was_a_question("two-unanswered")


def test_a_request_for_details_without_a_question_mark_counts(monkeypatch):
    import datetime as dt

    from app.agent import router

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    rows = [{"role": "assistant", "created_at": now,
             "content": "BOSS，請告訴我這篇文章的主題、受眾以及大約的篇幅，我馬上為您下筆。"}]
    monkeypatch.setattr(router.database, "recent_messages", lambda cid, limit=3, **k: rows)
    assert router._last_reply_was_a_question("asks-plainly")


@pytest.mark.parametrize("piece", ["把那個音量調小一點", "音量小一點", "調小聲一點", "順便截圖", "對了提醒我十點開會"])
def test_a_piece_that_asks_for_something_of_its_own_is_not_the_rest(running, piece):
    """Installed log, 2026-11-11: 「把那個音量調小一點」, said while 「打開YouTube，播放音樂」
    was being checked, was joined onto it and the whole run again - a second YouTube
    tab and forty more seconds."""
    _last(running, "打開YouTube，播放音樂", 13.0)
    out = ic.handle("amend-own", piece)
    assert out["type"] == ic.NEW_TASK and "merged_text" not in out


def test_a_turn_taken_over_while_held_in_a_slow_tool_is_still_taken_over():
    """The turn that takes over registers a new record, which forgets the interrupt kind
    noted on the old one. Held in a tool, the old turn then read 「no interrupt」 and
    「好的，我已經停下來了…」 was saved between the owner's sentence and its answer."""
    cancellation.start("held-turn")
    cancellation.set_active("held-turn")
    try:
        assert not cancellation.newer_turn_started()
        cancellation.request_cancel("held-turn")
        cancellation.note_interrupt("held-turn", ic.NEW_TASK)
        # The turn that takes over begins - on its own request thread. (On this same
        # thread a second `start` is this turn registering again, and its stop stays a
        # stop: P0, 2026-12-04.)
        import threading

        takeover = threading.Thread(target=lambda: cancellation.start("held-turn", accepted_at=0.0))
        takeover.start()
        takeover.join(5)
        assert cancellation.status("held-turn")["interrupt"] is None
        assert cancellation.newer_turn_started() and ic.taken_over("held-turn")
        from app.agent import loop as loop_module

        env = loop_module._cancel_envelope([], None, 0.0, {}, None)
        assert env["meta"].get("superseded") and "停下來" not in env["friendly_message"]
    finally:
        cancellation.set_active(None)
