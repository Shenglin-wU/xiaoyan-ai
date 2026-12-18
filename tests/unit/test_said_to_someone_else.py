"""A sentence the owner said to someone else is left unanswered.

Installed log, 2026-11-10 17:28: the owner took a phone call on the speaker. Their voice
passes the voiceprint, so no name is needed - and 小言 answered thirteen sentences of the
call out loud (「王先生您好…不過我是 AI 管家」). The orb reports the situation (no name,
someone else just heard); the light model reads whom the sentence was for; only a sure
「someone else」 leaves it unanswered, unsaved and unlearned-from.
"""

from __future__ import annotations

import datetime
import time

import pytest

from app.agent import addressed, intent_judgment, router, turn_context
from app.db import database
from app.orb import voice_native as V

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 11, 10, 9, 28, 7, tzinfo=UTC)


def _msg(role, text, seconds_ago):
    return {"role": role, "content": text,
            "created_at": (NOW - datetime.timedelta(seconds=seconds_ago)).isoformat()}


# ---- the situation ------------------------------------------------------------------

def test_a_question_asked_seconds_ago_with_nothing_said_since():
    assert addressed.just_asked([_msg("user", "幫我刪掉舊檔", 20), _msg("assistant", "要我動手嗎？", 12)], NOW)
    assert not addressed.just_asked([_msg("assistant", "要我動手嗎？", 120)], NOW)          # long ago
    assert not addressed.just_asked([_msg("assistant", "查好了。", 5)], NOW)               # no question
    assert not addressed.just_asked([_msg("assistant", "要我動手嗎？", 12), _msg("user", "等一下", 5)], NOW)
    assert not addressed.just_asked([], NOW)


# ---- the reading -----------------------------------------------------------------------

@pytest.mark.parametrize("answer,left", [
    ('{"for_me": false, "why": "向電話裡的人自我介紹"}', True),
    ('好的：{"for_me": false, "why": "x"} ', True),
    ('{"for_me": true, "why": "要我查資料"}', False),
    ('{"for_me": "false"}', False),          # not the asked answer: no judgement
    ("看起來不是對我說的", False),
    ("", False),
    (None, False),
])
def test_only_a_sure_someone_else_leaves_it_unanswered(answer, left):
    seen = []

    def call(prompt):
        seen.append(prompt)
        return answer

    got = addressed.said_to_someone_else("我是範例房屋的王先生",
                                         [_msg("assistant", "好的，我已經停下來了", 6500)],
                                         llm_call=call, now=NOW)
    assert got is left
    assert "我是範例房屋的王先生" in seen[0] and "1 小時前" in seen[0]


def test_no_model_or_a_failing_one_is_no_judgement():
    def boom(prompt):
        raise RuntimeError("no network")

    assert not addressed.said_to_someone_else("我是，請問", [], llm_call=None)
    assert not addressed.said_to_someone_else("我是，請問", [], llm_call=boom)


def test_the_quiet_reply_is_never_spoken():
    env = addressed.envelope("FRIDAY")
    assert env["speakable_text"] == ""
    assert env["meta"]["not_for_me"] is True and env["meta"]["reason"] == "not_for_me"
    assert "FRIDAY" in env["friendly_message"]


# ---- through the router ---------------------------------------------------------------

@pytest.fixture
def judged(monkeypatch):
    """A provider that exists, and a judgement that says 「someone else」; counts the asks."""
    asked = []
    monkeypatch.setattr(router, "select_provider", lambda: (object(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)

    def make_caller(provider):
        def call(prompt):
            asked.append(prompt)
            return '{"for_me": false, "why": "said to a caller"}'
        return call

    monkeypatch.setattr(intent_judgment, "make_caller", make_caller)
    return asked


def _count(conv):
    return len(database.recent_messages(conv, limit=20))


def test_a_sentence_of_a_phone_call_is_left_alone_and_not_kept(judged, monkeypatch):
    learned = []
    from app.agent import lessons

    monkeypatch.setattr(lessons, "start", lambda *a, **k: learned.append(a))
    conv = "aside-call"
    env = router.handle_chat("不是不是，是你之前好像有來電，我不知道", conv, heard="among_others")
    assert env["meta"]["reason"] == "not_for_me" and env["meta"]["not_for_me"] is True
    assert env["speakable_text"] == "" and env["conversation_id"] == conv
    assert len(judged) == 1
    assert _count(conv) == 0                 # it was never 小言's conversation
    assert learned == []                     # and 「不是，是…」 said to a caller teaches nothing


def test_typed_text_and_other_clients_are_never_looked_at_twice(judged):
    env = router.handle_chat("我是範例房屋的王先生", "aside-typed")
    assert env["meta"].get("reason") != "not_for_me"
    assert judged == []


def test_a_command_a_fixed_route_owns_runs_whoever_else_is_in_the_room(judged):
    env = router.handle_chat("現在幾點", "aside-fixed", heard="among_others")
    assert env["meta"].get("reason") != "not_for_me"
    assert judged == []


def test_the_name_said_first_settles_it(judged):
    env = router.handle_chat("小言，我是範例房屋的王先生", "aside-named", heard="among_others")
    assert env["meta"].get("reason") != "not_for_me"
    assert judged == []


def test_a_reply_seconds_old_does_not_switch_the_reading_off(judged):
    """Review: the owner said 「喂」 before the caller was heard, 小言 answered 「我在，請說」,
    and every sentence after it passed unread - each answer renewing the exemption. The
    reading itself sees the last lines; there is no exemption."""
    conv = "aside-exchange"
    router._ensure_conversation(conv)
    router._save_message(conv, "user", "喂")
    router._save_message(conv, "assistant", "我在，請說。")
    env = router.handle_chat("我是範例房屋的王先生", conv, heard="among_others")
    assert env["meta"].get("reason") == "not_for_me"
    assert len(judged) == 1 and "我在，請說" in judged[0]      # the reading saw what was just said


def test_a_judgement_that_says_for_me_goes_on(monkeypatch, judged):
    monkeypatch.setattr(intent_judgment, "make_caller",
                        lambda provider: (lambda prompt: '{"for_me": true, "why": "a request"}'))
    env = router.handle_chat("中正路的大樓實價登錄", "aside-for-me", heard="among_others")
    assert env["meta"].get("reason") != "not_for_me"


def test_the_flag_does_not_outlive_its_turn():
    turn_context.set_heard("among_others")
    router.handle_chat("現在幾點", "aside-after")
    assert turn_context.heard() == ""


def test_only_this_computers_microphone_may_say_how_it_was_heard():
    from app.api import chat as chat_api

    local = chat_api.ChatRequest(message="x", heard="among_others")
    assert chat_api._heard(local) == {"heard": "among_others"}
    assert chat_api._heard(chat_api.ChatRequest(message="x", heard="among_others", source="remote")) == {}
    assert chat_api._heard(chat_api.ChatRequest(message="x", heard="whatever")) == {}
    assert chat_api._heard(chat_api.ChatRequest(message="x")) == {}


# ---- the orb's side ---------------------------------------------------------------------

@pytest.fixture
def voice(tmp_path):
    v = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None)
    v._log = lambda msg: None
    return v


def _someone_spoke(voice, seconds_ago=5.0):
    voice._other_person_at = time.time() - seconds_ago


def test_a_sentence_after_someone_elses_voice_is_sent_with_the_note(voice):
    _someone_spoke(voice)
    voice._note_how_heard("我是範例房屋的王先生", time.time())
    assert voice.heard_how("我是範例房屋的王先生") == "among_others"
    assert voice.heard_how("另一句話") == ""                    # only for the sentence itself


def test_no_note_when_the_room_is_quiet_or_they_were_heard_long_ago(voice):
    now = time.time()
    voice._note_how_heard("幫我查明天的天氣", now)
    assert voice.heard_how("幫我查明天的天氣") == ""
    _someone_spoke(voice, seconds_ago=120)
    voice._note_how_heard("我是範例房屋的王先生", now)
    assert voice.heard_how("我是範例房屋的王先生") == ""


def test_the_name_covers_what_follows_it_and_nothing_later(voice):
    """「小言」 ... 「幫我查…」: the name said alone settles whom the next words are for.
    It is a moment, not a flag: it cannot leak to a sentence a minute later."""
    _someone_spoke(voice)
    now = time.time()
    voice._name_said_at = now - 3
    voice._note_how_heard("幫我查明天的天氣", now)
    assert voice.heard_how("幫我查明天的天氣") == ""
    voice._name_said_at = now - 90
    voice._note_how_heard("我是範例房屋的王先生", now)
    assert voice.heard_how("我是範例房屋的王先生") == "among_others"


def test_words_that_stop_something_are_never_in_doubt(voice):
    _someone_spoke(voice)
    now = time.time()
    voice._note_how_heard("暫停", now)
    assert voice.heard_how("暫停") == ""
    # 「先不要發」 / 「算了」 stop something only when something is running...
    voice.task_running = lambda: True
    for said in ("先不要發", "算了", "不用了"):
        voice._note_how_heard(said, now)
        assert voice.heard_how(said) == "", said
        voice.note_not_for_me("我是，請問")
        assert not voice._left_to_the_others(said, name_hit=False), said
    # ...with nothing running they end a phone call as often as anything.
    voice.task_running = lambda: False
    voice._aside_until = 0.0
    voice._note_how_heard("不用了", now)
    assert voice.heard_how("不用了") == "among_others"


def test_a_sentence_the_owner_confirmed_is_not_asked_about_again(voice):
    _someone_spoke(voice)
    voice._note_how_heard("幫我查明天的天氣", time.time(), "confirmed_uncertain")
    assert voice.heard_how("幫我查明天的天氣") == ""


def test_a_voice_that_is_小言s_own_or_a_videos_is_not_a_person(voice, monkeypatch):
    monkeypatch.setattr(V, "_own_voice_active", lambda: True)
    voice._note_other_person()
    assert not voice._someone_else_was_just_heard()
    monkeypatch.setattr(V, "_own_voice_active", lambda: False)
    voice.media_playing = lambda: True
    voice._others_checked = (0.0, False)
    voice._note_other_person()
    assert not voice._someone_else_was_just_heard()
    voice.media_playing = lambda: False
    voice._others_checked = (0.0, False)
    voice._note_other_person()
    assert voice._someone_else_was_just_heard()


def test_while_the_owner_talks_to_someone_else_the_name_is_needed(voice):
    voice.note_not_for_me("我是範例房屋的王先生")
    assert voice._left_to_the_others("那可以啊，請問您什麼時候", name_hit=False)
    assert voice._left_to_the_others("太遠了，我是楊梅", name_hit=False)      # each one renews it
    assert not voice._left_to_the_others("停", name_hit=False)                # 停 always reaches 小言
    assert not voice._left_to_the_others("幫我查明天的天氣", name_hit=True)   # the name ends it
    assert not voice._left_to_the_others("那可以啊", name_hit=False)          # ...for good


def test_the_bare_name_ends_it_too(voice):
    """Review: 「小言」 said alone returned before the aside was cleared, so the very next
    sentence - the one the quiet line had asked for - was left alone again."""
    voice.note_not_for_me("我是範例房屋的王先生")
    voice._name_said_at = time.time()                # what _handle notes for a name, alone or not
    assert not voice._left_to_the_others("幫我查明天的天氣", name_hit=False)
    assert voice._aside_until == 0.0


def test_a_verdict_that_arrives_after_the_name_does_not_start_the_wait(voice):
    sent_at = time.time() - 3
    voice._heard = ("我是，請問", "among_others", sent_at)
    voice._name_said_at = sent_at + 1                # 「小言，…」 said while the first was being read
    voice.note_not_for_me("我是，請問")
    assert voice._aside_until == 0.0


def test_a_sentence_said_again_was_meant_for_xiaoyan(voice):
    voice.note_not_for_me("中正路的大樓實價登錄")
    assert not voice._left_to_the_others("中正路的大樓實價登入", name_hit=False)
    _someone_spoke(voice, 1)
    voice._note_how_heard("中正路的大樓實價登入", time.time())
    assert voice.heard_how("中正路的大樓實價登入") == ""       # and it is not asked about again
    voice._note_how_heard("我是範例房屋的王先生", time.time())
    assert voice.heard_how("我是範例房屋的王先生") == "among_others"   # only that sentence


def test_the_wait_ends_by_itself(voice):
    voice.note_not_for_me("我是，請問")
    voice._aside_until = time.time() - 1
    assert not voice._left_to_the_others("幫我查明天的天氣", name_hit=False)


def _orb(calls, **more):
    from types import SimpleNamespace

    panel = SimpleNamespace(
        clear_thinking=lambda: None,
        render_blocks=lambda reply: calls.append(("render", reply)),
        apply_fresh_start=lambda reply: None,
        _add=lambda who, text: calls.append((who, text)),
    )
    return SimpleNamespace(
        _voice_latency_turns={1: 100.0}, is_latest_voice_turn=lambda seq: True,
        set_busy=lambda value: None, _voice_active=True, _interrupted=False, panel=panel,
        _native_voice=SimpleNamespace(
            note_not_for_me=lambda text, sent_at=0.0: calls.append(("aside", text))),
        _voice_status=lambda label: None,
        _run_pending_followup=lambda: calls.append(("followup",)), **more)


def test_the_orb_shows_one_line_says_nothing_and_asks_for_the_name(monkeypatch):
    from app.orb.app import Orb

    calls = []
    monkeypatch.setattr("app.orb.app.latency_metrics.record_response", lambda **kw: None)
    monkeypatch.setattr("app.orb.app._speak_with_latency",
                        lambda text, **kw: calls.append(("speak", text)))
    line = addressed.quiet_line("FRIDAY")
    Orb._voice_reply(_orb(calls), {"display": line, "speakable": line, "status": "done",
                                   "meta": {"not_for_me": True}, "heard_text": "我是，請問"}, seq=1)
    assert ("sys", line) in calls
    assert ("aside", "我是，請問") in calls
    assert not any(c[0] in ("speak", "render") for c in calls)


def test_a_quiet_line_that_lost_its_meta_is_still_not_spoken(monkeypatch):
    """A result replayed after a restart carries the words but not the meta."""
    from app.orb.app import Orb

    calls = []
    monkeypatch.setattr("app.orb.app.latency_metrics.record_response", lambda **kw: None)
    monkeypatch.setattr("app.orb.app._speak_with_latency",
                        lambda text, **kw: calls.append(("speak", text)))
    for line in (addressed.quiet_line("FRIDAY"), addressed.unsure_yes_line("好", "FRIDAY")):
        calls.clear()
        Orb._voice_reply(_orb(calls), {"display": line, "speakable": line, "status": "done",
                                       "meta": {}}, seq=1)
        assert ("sys", line) in calls and not any(c[0] == "speak" for c in calls), line


def test_a_sentence_left_alone_mid_task_does_not_touch_the_task(monkeypatch):
    from app.orb.app import Orb

    calls = []
    orb = _orb(calls, _busy=True, _pending_followup=None)
    Orb._after_interrupt(orb, {"ok": True, "not_for_me": True, "task_running": True,
                               "reply": addressed.quiet_line("FRIDAY")}, "那可以啊，請問您什麼時候")
    assert ("aside", "那可以啊，請問您什麼時候") in calls
    assert orb._pending_followup is None and orb._interrupted is False


def test_the_quiet_line_is_not_fed_to_the_recogniser(monkeypatch):
    from app.orb import app as orb_app, cloud_stt

    noted = []
    monkeypatch.setattr(cloud_stt, "note_reply", lambda text: noted.append(text))
    orb_app._note_for_the_ear(addressed.quiet_line("FRIDAY"))
    orb_app._note_for_the_ear("明天多雲，17 到 24 度。")
    assert noted == ["明天多雲，17 到 24 度。"]


def test_the_note_is_made_where_every_sentence_is_sent(tmp_path, monkeypatch):
    sent = []
    v = V.NativeVoice(str(tmp_path), "", lambda text, uid="": sent.append(text), lambda: "小言",
                      lambda s: None)
    v._log = lambda msg: None
    monkeypatch.setattr(V.voice_out, "is_recent_echo", lambda text: False)
    v._other_person_at = time.time() - 3
    v._dispatch_text("我是範例房屋的王先生", "voice", utterance_id="u-aside-1")
    assert sent == ["我是範例房屋的王先生"]
    assert v.heard_how(sent[0]) == "among_others"
    v._name_said_at = time.time()                    # 「小言，…」: no doubt whom it is for
    v._dispatch_text("幫我查明天的天氣", "voice", utterance_id="u-aside-2")
    assert v.heard_how("幫我查明天的天氣") == ""


# ---- what the review found on the server's side -----------------------------------------

def test_a_bare_yes_heard_among_others_approves_nothing(judged, monkeypatch):
    """「好」 said to the caller reached the pending confirmation before anything read it."""
    from app.agent import confirmation

    handled = []
    monkeypatch.setattr(confirmation, "by_conversation",
                        lambda cid: type("P", (), {"summary": "把 12 個檔案移到資源回收筒", "token_hash": "t"})())
    monkeypatch.setattr(router, "_handle_pending_confirmation", lambda *a, **k: handled.append(a) or {})
    env = router.handle_chat("好", "aside-yes", heard="among_others")
    assert env["meta"]["not_for_me"] is True and "不確定" in env["friendly_message"]
    assert env["meta"]["unsure"] is True             # ...and the orb does not start waiting for the name
    assert env["speakable_text"] == ""
    assert handled == [] and judged == []            # nothing approved, and no model needed to say so
    # Typed, the same word is the answer it always was.
    router.handle_chat("好", "aside-yes-typed")
    assert len(handled) == 1
    # Said seconds after 小言 asked, with nothing in between, it is the answer.
    conv = "aside-yes-asked"
    router._ensure_conversation(conv)
    router._save_message(conv, "assistant", "先跟你確認一下：把 12 個檔案移到資源回收筒。要我動手嗎？")
    router.handle_chat("好", conv, heard="among_others")
    assert len(handled) == 2


def test_with_nothing_waiting_a_short_word_is_an_ordinary_word(judged, monkeypatch):
    """Review: 「繼續」「OK」「這個」 each got the unsure line although nothing was waiting
    for a yes - and the line started the wait for the name."""
    monkeypatch.setattr(intent_judgment, "make_caller",
                        lambda provider: (lambda prompt: '{"for_me": true, "why": "an instruction"}'))
    for said in ("繼續", "OK", "這個"):
        env = router.handle_chat(said, "aside-short-" + said, heard="among_others")
        assert not (env.get("meta") or {}).get("not_for_me"), said


def test_a_parting_word_read_as_meant_for_xiaoyan_puts_it_to_rest(monkeypatch, judged):
    """「不用了」 no longer rests 小言 in the orb when other people are talking; read as
    meant for 小言 it must still rest it - not be answered 「目前沒有正在進行的工作，不用停」."""
    monkeypatch.setattr(intent_judgment, "make_caller",
                        lambda provider: (lambda prompt: '{"for_me": true, "why": "told to rest"}'))
    for said in ("不用了", "沒事了"):
        env = router.handle_chat(said, "aside-rest-" + said, heard="among_others")
        assert env["meta"].get("reason") == "standby" and env["meta"].get("enter_standby") is True, said


def test_a_greeting_or_a_parting_word_is_read_like_any_other_sentence(judged):
    for said in ("喂你好", "好，掰掰", "晚安"):
        env = router.handle_chat(said, "aside-social-" + said, heard="among_others")
        assert env["meta"].get("reason") == "not_for_me", said
    assert len(judged) == 3


def test_a_hearing_check_is_always_answered(judged):
    env = router.handle_chat("有聽到嗎", "aside-hear", heard="among_others")
    assert env["meta"].get("reason") != "not_for_me"
    assert judged == []


def test_a_sentence_left_unanswered_leaves_nothing_behind(judged, monkeypatch):
    from app.agent import route_lessons

    noted, graphs = [], []
    monkeypatch.setattr(route_lessons, "note_reply", lambda *a, **k: noted.append(a))
    monkeypatch.setattr(router, "_attach_complex_task_graph", lambda *a, **k: graphs.append(a))
    env = router.handle_chat("你想要找什麼樣的土地", "aside-nothing", heard="among_others")
    assert env["meta"]["not_for_me"] is True
    assert noted == [] and graphs == []


def test_the_work_order_does_not_keep_a_sentence_that_was_not_for_xiaoyan():
    from app.team import service

    order = service.start("幫我整理一下那位先生說想看範例社區的事情", "aside-order", request_id="aside-req-1")
    if order is None:                                  # this sentence is not one the team tracks
        pytest.skip("not tracked")
    service.finish(order["id"], addressed.envelope("小言"))
    kept = service.get_work_order(order["id"])
    assert kept is not None and "範例社區" not in str(kept)
    # The same request arriving again (a retry after a restart) is not 「another
    # instruction」: it gets the quiet result back, not a spoken failure.
    again = service.start("幫我整理一下那位先生說想看範例社區的事情", "aside-order", request_id="aside-req-1")
    assert again["_request_reused"] is True and again["_request_conflict"] is False


def test_mid_task_a_sentence_for_someone_else_stops_nothing(monkeypatch):
    from app.agent import interrupt_controller
    from app.api import tasks as tasks_api

    handled = []
    monkeypatch.setattr(interrupt_controller, "handle",
                        lambda *a, **k: handled.append(a) or {"handled": True, "type": "new_task",
                                                               "needs_followup_turn": True})
    monkeypatch.setattr(interrupt_controller, "_last_user_message", lambda cid: ("幫我整理桌面的檔案", 20.0))
    seen = {}

    def reading(text, conv, *, doing_now=""):
        seen["doing_now"] = doing_now
        return True

    monkeypatch.setattr(router, "said_to_someone_else", reading)
    req = tasks_api.InterruptRequest(text="我是範例房屋的王先生", modality="voice", heard="among_others")
    out = tasks_api.interrupt_task("aside-mid", req)
    assert out["not_for_me"] is True and out["handled"] is False and handled == []
    assert seen["doing_now"] == "幫我整理桌面的檔案"     # the reading knows what is being worked on
    # Every word that stops the task is never asked about, and neither is typed text.
    for req in (tasks_api.InterruptRequest(text="算了", modality="voice", heard="among_others"),
                tasks_api.InterruptRequest(text="暫停", modality="voice", heard="among_others"),
                tasks_api.InterruptRequest(text="不要動", modality="voice", heard="among_others"),
                tasks_api.InterruptRequest(text="先這樣", modality="voice", heard="among_others"),
                tasks_api.InterruptRequest(text="我是範例房屋的王先生")):
        handled.clear()
        seen.clear()
        tasks_api.interrupt_task("aside-mid", req)
        assert len(handled) == 1 and not seen, req.text
    # A bare yes said while the task runs answers nothing - it must not wait in the queue
    # for the question the task ends on.
    for said in ("好", "可以", "好的"):
        handled.clear()
        out = tasks_api.interrupt_task("aside-mid", tasks_api.InterruptRequest(
            text=said, modality="voice", heard="among_others"))
        assert out["not_for_me"] is True and out["unsure"] is True and handled == [], said


def test_what_is_being_worked_on_goes_into_the_reading():
    seen = []
    addressed.said_to_someone_else("不是這個，是另外一個資料夾", [], llm_call=lambda p: seen.append(p) or "{}",
                                   doing_now="幫我整理桌面的檔案")
    assert "幫我整理桌面的檔案" in seen[0] and "叫停" in seen[0]
    addressed.said_to_someone_else("我是，請問", [], llm_call=lambda p: seen.append(p) or "{}")
    assert "正在做" not in seen[1]


# ---- a turn stopped by the next words is not a reply to read ---------------------------

@pytest.mark.parametrize("kind,superseded", [
    ("new_task", True), ("amend", True), ("correct", True), ("constrain", True), ("redirect", True),
    ("cancel", False), ("pause", False), ("", False),
])
def test_a_turn_the_next_words_took_over_is_not_saved_as_having_stopped(monkeypatch, kind, superseded):
    from app.agent import cancellation, loop

    monkeypatch.setattr(cancellation, "active", lambda: "c-taken")
    monkeypatch.setattr(cancellation, "status", lambda cid: {"interrupt": kind})
    monkeypatch.setattr(loop, "_envelope",
                        lambda status, text, steps, provider, t0, **kw: {"status": status, "friendly_message": text})
    env = loop._cancel_envelope([], None, 0.0, {}, None)
    assert bool((env.get("meta") or {}).get("superseded")) is superseded
    assert ("我已經停下來了" in env["friendly_message"]) is (not superseded)


def test_the_orbs_interrupt_carries_the_note_only_when_there_is_one(monkeypatch):
    from app.orb import app as orb_app

    bodies = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"handled": false}'

    def fake_open(req, timeout=0):
        import json as _json

        bodies.append(_json.loads(req.data.decode("utf-8")))
        return _Resp()

    monkeypatch.setattr(orb_app.urllib.request, "urlopen", fake_open)
    orb_app._post_interrupt("orb", "我是，請問", "voice", heard="among_others")
    orb_app._post_interrupt("orb", "停", "voice")
    assert bodies[0]["heard"] == "among_others" and "heard" not in bodies[1]


# ---- the orb's sentence handler itself (the second review: nothing drove it) ------------

def _hear(tmp_path, monkeypatch, said, *, someone_else=True, in_aside=False, owner=True):
    """One sentence through the real `_handle`: returns (voice, what was sent on, rested)."""
    import numpy as np

    sent, rested = [], []
    v = V.NativeVoice(str(tmp_path), "", lambda text, uid="": sent.append(text), lambda: "小言",
                      lambda s: None)
    v._log = lambda msg: None
    v._model = None
    verdict = {"owner": True, "score": 0.62} if owner else {"owner": None, "reason": "unsure", "score": 0.3}
    monkeypatch.setattr(v, "_owner_verdict", lambda audio: dict(verdict))
    monkeypatch.setattr(v, "_transcribe_audio", lambda *a, **k: {
        "ok": True, "text": said, "source": "dedicated:test", "avg_lp": -0.2, "no_sp": 0.05})
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(V, "_speak_status_with_latency", lambda *a, **k: None)
    monkeypatch.setattr(v, "enter_standby", lambda **k: rested.append(True))
    monkeypatch.setattr(v, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    if someone_else:
        v._other_person_at = time.time() - 4
    if in_aside:
        v.note_not_for_me("我是範例房屋的王先生")
    v._handle(np.full(32000, 0.05, dtype=np.float32), 2.0, 0.08)
    return v, sent, rested


def test_the_bare_name_through_the_handler_ends_the_wait(tmp_path, monkeypatch):
    v, sent, _rested = _hear(tmp_path, monkeypatch, "小言", in_aside=True)
    assert v._aside_until == 0.0 and v._name_covers()
    assert not v._left_to_the_others("幫我查明天的天氣", name_hit=False)


def test_a_word_that_can_only_be_a_command_rests_xiaoyan_whoever_is_in_the_room(tmp_path, monkeypatch):
    for said in ("待機", "你先休息", "閉嘴", "睡覺"):
        _v, sent, rested = _hear(tmp_path, monkeypatch, said, in_aside=True)
        assert rested == [True] and sent == [], said


def test_a_parting_word_among_other_peoples_talk_is_not_acted_on_here(tmp_path, monkeypatch):
    # While the owner talks to someone else: left alone.
    _v, sent, rested = _hear(tmp_path, monkeypatch, "不用了", in_aside=True)
    assert rested == [] and sent == []
    # Someone else just heard, no aside yet: sent on for the server to read.
    _v, sent, rested = _hear(tmp_path, monkeypatch, "不用了")
    assert rested == [] and sent == ["不用了"]
    # A quiet room: it rests 小言 as it always did.
    _v, sent, rested = _hear(tmp_path, monkeypatch, "不用了", someone_else=False)
    assert rested == [True] and sent == []


def test_while_only_the_reading_runs_a_parting_word_is_not_a_real_cancel(voice):
    """`task_running` is the orb's busy flag - also set while the server reads whom a
    sentence was for. 「不用了，謝謝」 two seconds later was a real cancel, answered aloud."""
    from types import SimpleNamespace

    orb = SimpleNamespace(_busy=True, _reading_whom=True)
    voice.task_running = lambda: bool(orb._busy) and not orb._reading_whom
    assert not voice._never_in_doubt("不用了")
    orb._reading_whom = False
    assert voice._never_in_doubt("不用了")
    assert voice._never_in_doubt("停")                       # 停 never depends on any of it


def test_the_wait_is_not_started_by_a_line_xiaoyan_was_unsure_about(monkeypatch):
    from app.orb.app import Orb

    calls = []
    orb = _orb(calls)
    Orb._left_alone(orb, addressed.unsure_yes_line("好", "FRIDAY"), "好", unsure=True)
    assert not any(c[0] == "aside" for c in calls) and any(c[0] == "sys" for c in calls)


def test_a_verdict_for_an_earlier_sentence_is_held_against_when_it_was_sent(voice):
    """Review: the guard compared with the LAST sentence sent; a 「小言，…」 sent since moved
    that time past the name and the wait started anyway."""
    first_sent = time.time() - 5
    voice._name_said_at = first_sent + 2                     # 「小言，幫我…」 said after the first went out
    voice._heard = ("幫我查明天的天氣", "", time.time())      # ...and dispatched since
    voice.note_not_for_me("我是，請問", first_sent)
    assert voice._aside_until == 0.0


# ---- after a long quiet the owner's voice alone no longer means 小言 ----------------------
# Owner, 2026-11-11: 「我沒開語音 他自己收聽我的對話」. The microphone had been on since the
# evening before (the rest he asked for was heard wrong and never took); explaining 小言
# to a visitor the next afternoon, thirty-five sentences were sent out, run and answered.

def test_after_a_long_quiet_the_owners_voice_needs_the_name(tmp_path, monkeypatch):
    import numpy as np

    def hear(said, *, quiet_for, local_model=True):
        sent, asked = [], []
        v = V.NativeVoice(str(tmp_path), "", lambda text, uid="": sent.append(text), lambda: "小言",
                          lambda s: None)
        v._log = lambda msg: None
        v._model = object() if local_model else None

        def transcribe(audio, peak, live_token=0, *, local_only=False, **k):
            asked.append("local" if local_only else "cloud")
            return {"ok": True, "text": said, "source": "local" if local_only else "dedicated:test",
                    "avg_lp": -0.2, "no_sp": 0.05}

        monkeypatch.setattr(v, "_owner_verdict", lambda audio: {"owner": True, "score": 0.6})
        monkeypatch.setattr(v, "_transcribe_audio", transcribe)

        class _Cloud:
            def available(self):
                return True

        def confirm(audio, *a, **k):           # the cloud's check of a name heard only here
            asked.append("cloud")
            return {"ok": True, "text": said, "source": "dedicated:test", "candidates": []}
        monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: _Cloud())
        monkeypatch.setattr(v, "_dedicated_transcribe_result", confirm)
        monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
        monkeypatch.setattr(V, "_speak_status_with_latency", lambda *a, **k: None)
        monkeypatch.setattr(v, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
        v._talked_to_at = time.time() - quiet_for
        v._handle(np.full(32000, 0.05, dtype=np.float32), 2.0, 0.08)
        return sent, asked

    # Talking with 小言 a minute ago: no name needed, as always.
    sent, asked = hear("它底層邏輯是什麼", quiet_for=60)
    assert sent == ["它底層邏輯是什麼"] and asked == ["cloud"]
    # Seventeen hours later, explaining it to a visitor: nothing is sent on, and nothing
    # leaves this computer - the recogniser here listens for the name.
    sent, asked = hear("它底層邏輯是什麼", quiet_for=17 * 3600)
    assert sent == [] and asked == ["local"]
    # With the name it is a request again, and the cloud hears the whole sentence.
    sent, asked = hear("小言它底層邏輯是什麼", quiet_for=17 * 3600)
    assert len(sent) == 1 and asked == ["local", "cloud"]
    # No recogniser on this computer: the cloud has to hear it to find the name, but a
    # sentence without the name is still not run.
    sent, asked = hear("它底層邏輯是什麼", quiet_for=17 * 3600, local_model=False)
    assert sent == [] and asked == ["cloud"]
    # 「停」 always reaches 小言.
    sent, _asked = hear("停", quiet_for=17 * 3600)
    assert sent == ["停"]


def test_what_restarts_the_quiet(voice):
    voice._talked_to_at = time.time() - 3 * V.IDLE_NAME_S
    assert voice._name_needed_again()
    voice._name_said_at = time.time()                      # the name
    assert not voice._name_needed_again()
    voice._name_said_at = 0.0
    voice._note_how_heard("幫我查明天的天氣", time.time())   # a sentence said to 小言
    assert not voice._name_needed_again()
    voice._talked_to_at = time.time() - 3 * V.IDLE_NAME_S
    voice._other_person_at = time.time() - 2
    voice._note_how_heard("我是範例房屋的王先生", time.time())   # one that may be someone else's does not
    assert voice._name_needed_again()
    voice.note_talked_to()                                  # ...until the server says it was for 小言
    assert not voice._name_needed_again()


def test_the_long_quiet_can_be_switched_off(voice, monkeypatch):
    monkeypatch.setattr(V, "IDLE_NAME_S", 0.0)
    voice._talked_to_at = time.time() - 99999
    assert not voice._name_needed_again()


# ---- one word: 停 from anyone, 好 / 對 / 不 as an answer --------------------------------------
# Found while testing the stop words (2026-11-11): every one-character transcript was
# noise, so a lone 「停」 - THE stop word - and a 「好」 answering 小言's question were both
# answered 「沒有辨識清楚，請再說一次」.

def test_a_lone_stop_is_never_noise():
    from app.voice import transcript_filter as tf

    assert not tf.looks_like_noise("停", wake_name="小言")
    assert not tf.looks_like_noise("停", wake_name="小言", trusted_voice=True)
    for said in ("好", "對", "不", "要"):
        assert not tf.looks_like_noise(said, wake_name="小言", trusted_voice=True), said
        assert tf.looks_like_noise(said, wake_name="小言"), said      # a quiet room says these too
    for said in ("嗯", "啊", "的"):
        assert tf.looks_like_noise(said, wake_name="小言", trusted_voice=True), said


def test_a_one_word_answer_is_sent_only_when_there_is_something_to_answer(tmp_path, monkeypatch):
    from app.orb import cloud_stt

    monkeypatch.setitem(cloud_stt._LAST_REPLY, "at", time.time() - 8)       # 小言 asked 8 s ago
    _v, sent, _rested = _hear(tmp_path, monkeypatch, "好", someone_else=False)
    assert sent == ["好"]
    monkeypatch.setitem(cloud_stt._LAST_REPLY, "at", time.time() - 600)     # nothing said for ten minutes
    _v, sent, _rested = _hear(tmp_path, monkeypatch, "好", someone_else=False)
    assert sent == []
    _v, sent, _rested = _hear(tmp_path, monkeypatch, "停", someone_else=False)
    assert sent == ["停"]                                                    # 停 needs no question


def test_talking_over_a_video_is_read_like_talk_among_others(voice):
    """「不是，不是阿嬤，阿嬤特拉斯」 said over YouTube was sent as a command and web pages
    were searched (installed records, 2026-11-15 12:23): the owner reacting to what plays."""
    voice.media_playing = lambda: True
    voice._others_checked = (0.0, False)
    voice._note_how_heard("不是，不是阿嬤，阿嬤特拉斯", time.time())
    assert voice.heard_how("不是，不是阿嬤，阿嬤特拉斯") == "among_others"
    voice._note_how_heard("暫停", time.time())                     # a stop is never in doubt
    assert voice.heard_how("暫停") == ""
    voice.media_playing = lambda: False
    voice._others_checked = (0.0, False)
    voice._note_how_heard("幫我查明天的天氣", time.time())
    assert voice.heard_how("幫我查明天的天氣") == ""

def test_the_other_persons_voice_keeps_the_wait_going(voice, monkeypatch):
    """Installed log, 2026-11-20 19:18-19:22: 小言 left one sentence alone and asked for the
    name for 60 s, but only the owner's own sentences renewed that. The colleague did most of
    the talking (a song playing too), the wait ran out, and 13 sentences were sent."""
    monkeypatch.setattr(V, "_own_voice_active", lambda: False)
    voice.media_playing = lambda: True
    voice._others_checked = (0.0, False)
    voice.note_not_for_me("他說那塊地要先分割")
    voice._aside_until = time.time() + 2               # nearly over...
    voice._note_other_person()                          # ...when the colleague speaks again
    assert voice._aside_until > time.time() + V.ASIDE_S - 5
    assert not voice._someone_else_was_just_heard()    # a song's voice is still not a person
    assert voice._left_to_the_others("我們的", name_hit=False)
    assert not voice._left_to_the_others("小言，幫我查天氣", name_hit=True)   # the name ends it


def test_another_voice_starts_no_wait_by_itself(voice, monkeypatch):
    monkeypatch.setattr(V, "_own_voice_active", lambda: False)
    voice.media_playing = lambda: False
    voice._others_checked = (0.0, False)
    voice._note_other_person()
    assert voice._aside_until == 0.0
    assert not voice._left_to_the_others("幫我查明天的天氣", name_hit=False)
