"""A phone call taken on the handset is not answered.

Installed log, 2026-11-14 16:46 (0.1.94): the owner picked up the phone - 「喂，範例房屋
楊梅某某店你好，很高興為您服務」, 「陳大哥的車是有鑰匙啊」, 「你已經借了，你有跟開發聯絡嗎」
- and 小言 answered each of the three, aloud, into the call. The earlier work (a call on
the SPEAKER, 2026-11-11) starts from another person's voice being heard; on the handset
there is none. So the orb sends the weaker note 「no name」 with every such sentence, and
the model that answers it is told the situation and may answer with a mark alone, which
ends the turn as a sentence left unanswered - no second model, no added wait.
"""
from __future__ import annotations

import time

import pytest

from app.agent import addressed, progress, router
from app.agent.skills import youtube_play
from app.db import database
from app.orb import voice_native as V


def test_the_mark_is_known_however_it_is_bracketed():
    for said in ("〔不是對我說的〕", "[不是對我說的]", "（不是對我說的）", " 〔不是對我說的〕\n"):
        assert addressed.is_aside_mark(said)
    assert not addressed.is_aside_mark("這句聽起來不是對我說的，不過我還是幫你查了一下明天的天氣")
    assert not addressed.is_aside_mark("好的，馬上處理。")
    assert addressed.begins_aside_mark("〔不是") and addressed.begins_aside_mark("  〔不是對我說的〕")
    assert not addressed.begins_aside_mark("好的")
    assert addressed.ASIDE_MARK in addressed.aside_note()


@pytest.mark.parametrize("said", ["喂", "喂你好", "喂，您好", "喂喂", "喂，請說", "喂你好請問哪位"])
def test_喂_with_no_name_is_the_phone_being_picked_up(said):
    assert addressed.answers_the_phone(said)


@pytest.mark.parametrize("said", ["喂，幫我播音樂", "你好", "喂，範例房屋某某店你好", "早安"])
def test_a_request_or_a_plain_greeting_is_not_that(said):
    assert not addressed.answers_the_phone(said)


def test_the_weaker_note_is_taken_from_this_computer_only():
    from app.api import chat as chat_api

    assert chat_api._heard(chat_api.ChatRequest(message="x", heard="no_name")) == {"heard": "no_name"}
    assert chat_api._heard(chat_api.ChatRequest(message="x", heard="no_name", source="remote")) == {}


# -- the server ----------------------------------------------------------------------------

@pytest.fixture
def turn(monkeypatch):
    """A whole turn with the model scripted: what it was told, and what it answers."""
    seen = {}

    class _Provider:
        name = "fake"
        model = "fake-model"

    def loop(provider, message, **kw):
        seen["note"] = kw.get("context_note") or ""
        seen["profile"] = kw.get("task_profile") or {}
        return {"status": progress.DONE, "friendly_message": seen.get("answer", "好的。"), "steps": [],
                "confirmation": None, "context_update": {}, "meta": {}}

    monkeypatch.setattr(router, "select_provider", lambda: (_Provider(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_apply_brain", lambda *a, **k: {})
    monkeypatch.setattr(router, "_dispatch_skill", lambda *a, **k: None)
    monkeypatch.setattr(router.direct_local_tasks, "maybe_handle", lambda *a, **k: None)
    monkeypatch.setattr(router, "_task_skill_eligible", lambda *a, **k: False)
    monkeypatch.setattr(router, "_web_preflight", lambda *a, **k: {"stop": False, "note_addition": ""})
    monkeypatch.setattr(router, "_run_real_price_if_ready", lambda *a, **k: None)
    monkeypatch.setattr(router.loop, "run_tool_loop", loop)
    return seen


def _kept(conv):
    return [m["content"] for m in database.recent_messages(conv, limit=20)]


def test_a_sentence_of_the_call_is_left_unanswered_and_not_kept(turn):
    turn["answer"] = addressed.ASIDE_MARK
    conv = "handset-call"
    env = router.handle_chat("陳大哥的車是有鑰匙啊", conv, client_mode="voice_direct", heard="no_name")
    assert addressed.ASIDE_MARK in turn["note"] and turn["profile"].get("maybe_aside") is True
    assert env["meta"]["not_for_me"] is True and env["meta"]["reason"] == "not_for_me"
    assert env["speakable_text"] == "" and addressed.ASIDE_MARK not in env["friendly_message"]
    assert addressed.is_quiet_line(env["friendly_message"])
    assert _kept(conv) == []                              # neither the sentence nor a reply


def test_a_sentence_said_to_xiaoyan_is_answered_as_before(turn):
    turn["answer"] = "玉山，主峰 3,952 公尺。"
    conv = "handset-mine"
    env = router.handle_chat("台灣最高的山是哪一座", conv, client_mode="voice_direct", heard="no_name")
    assert addressed.ASIDE_MARK in turn["note"]            # the model was told the situation
    assert not (env.get("meta") or {}).get("not_for_me") and "玉山" in env["friendly_message"]
    assert len(_kept(conv)) == 2


def test_typed_text_is_never_told_any_of_this(turn):
    router.handle_chat("陳大哥的車是有鑰匙啊", "handset-typed")
    assert addressed.ASIDE_MARK not in turn["note"] and not turn["profile"].get("maybe_aside")


def test_the_answer_to_a_question_xiaoyan_just_asked_is_an_answer(turn):
    conv = "handset-asked"
    router._save_message(conv, "user", "幫我訂位")
    router._save_message(conv, "assistant", "要訂哪一家、幾點？")
    router.handle_chat("老地方七點", conv, client_mode="voice_direct", heard="no_name")
    assert addressed.ASIDE_MARK not in turn["note"]


def test_喂_alone_is_left_unanswered_before_any_greeting_can_take_it(turn):
    env = router.handle_chat("喂你好", "handset-hello", client_mode="voice_direct", heard="no_name")
    assert env["meta"]["not_for_me"] is True and "note" not in turn        # no model was asked
    typed = router.handle_chat("喂你好", "handset-hello-typed")
    assert not (typed.get("meta") or {}).get("not_for_me")


def test_the_flag_ends_with_its_turn(turn):
    router.handle_chat("陳大哥的車是有鑰匙啊", "handset-flag", client_mode="voice_direct", heard="no_name")
    assert addressed.ASIDE_MARK in turn["note"]
    router.handle_chat("陳大哥的車是有鑰匙啊", "handset-flag2")
    assert addressed.ASIDE_MARK not in turn["note"]         # the next turn, typed, has none


# -- the loop: the mark ends the turn and is never shown or said -----------------------------

def test_the_mark_is_neither_streamed_nor_previewed(monkeypatch):
    from types import SimpleNamespace

    from app.agent import loop, progress_bus

    events = []

    class _Emitter:
        def emit(self, kind, **kw):
            events.append((kind, (kw.get("data") or {}).get("text")))

    class _Provider:
        name, model = "fake", "fake-model"

        def generate(self, messages, tools, on_delta=None, **kw):
            for piece in ("〔不是", "對我說的〕"):
                on_delta(piece)
            return SimpleNamespace(text=addressed.ASIDE_MARK, has_tool_calls=False, tool_calls=[],
                                   is_incomplete=False, usage={})

    resp = loop._generate_with_heartbeat(_Provider(), [], [], _Emitter(), None, cancel_token=None,
                                         timeout_s=5.0)
    assert resp.text == addressed.ASIDE_MARK
    assert not [e for e in events if e[0] in (progress_bus.STREAMING, progress_bus.SPEAKING_PREVIEW)]


# -- the orb -------------------------------------------------------------------------------

@pytest.fixture
def voice(tmp_path):
    v = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None)
    v._log = lambda msg: None
    return v


def test_a_sentence_with_no_name_and_nobody_else_carries_the_weaker_note(voice):
    voice._note_how_heard("陳大哥的車是有鑰匙啊", time.time())
    assert voice.heard_without_name("陳大哥的車是有鑰匙啊")
    assert voice.heard_how("陳大哥的車是有鑰匙啊") == ""      # nothing else in the orb changes for it
    assert not voice.heard_without_name("另一句話")


def test_the_name_or_a_stop_word_carries_no_note(voice):
    now = time.time()
    voice._name_said_at = now
    voice._note_how_heard("幫我查明天的天氣", now)
    assert not voice.heard_without_name("幫我查明天的天氣")
    voice._name_said_at = 0.0
    voice._note_how_heard("暫停", now)
    assert not voice.heard_without_name("暫停")


def test_someone_else_in_the_room_is_still_the_stronger_note(voice):
    voice._other_person_at = time.time() - 5
    voice._note_how_heard("我是範例房屋的王先生", time.time())
    assert voice.heard_how("我是範例房屋的王先生") == "among_others"
    assert not voice.heard_without_name("我是範例房屋的王先生")


# -- found on the way ----------------------------------------------------------------------

@pytest.mark.parametrize("said", ["這首是誰的音樂", "現在播的是什麼歌", "這首歌叫什麼名字", "剛剛那首是誰唱的"])
def test_a_question_about_what_is_playing_is_not_a_request_to_play(said):
    """「這首是誰的音樂」 searched for 「是誰音樂」 and played it over the song asked about."""
    assert youtube_play.build_target(said) is None


def test_a_request_to_play_is_still_one():
    assert youtube_play.build_target("播放周杰倫的稻香") is not None
