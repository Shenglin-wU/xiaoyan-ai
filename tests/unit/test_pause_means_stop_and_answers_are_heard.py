"""「我叫他暫停 他還是繼續操作電腦」 and 「我常常要說兩次」 (installed log, 2026-11-10).

- 「暫停」 said while a page was being operated was on no stop list: it was taken as a NEW
  task, the old one was cancelled and 「暫停」 was handed to the model, which went on clicking
  until the owner said it again 26 seconds later.
- 「永久刪除」, the answer to 「…是否要永久刪除此粉絲專頁？」, was thrown away as an echo of the
  question although the voiceprint had vouched for the voice.
- 「確定就用那個方式」, said over the end of 小言's own question at voiceprint 0.394, was
  ignored for not calling the name.
"""

from __future__ import annotations

import time

import pytest

from app.agent import cancellation, interrupt_controller as ic, interrupt_intent as ii

STOPS = ["暫停", "暫停。", "先暫停", "暫停一下", "暫停操作", "你先暫停", "停", "停停停", "好了停", "喂停", "停止操作",
         "不要動", "不要再動了", "別動", "別再點了", "不要點了", "不要繼續", "不要繼續了", "不用再做了",
         "你不要再操作了", "不要操作", "先不要", "先不要做", "先別弄了", "不要弄了", "住手", "中止", "中斷", "夠了",
         "慢著", "等等等等", "先這樣", "先到這裡", "到這裡就好"]
NOT_STOPS = ["暫停音樂", "把音樂暫停", "暫停播放", "暫停影片", "停止錄影", "幫我寫一份停水通知", "不要用瀏覽器查",
             "先這樣，然後幫我存檔", "等一下提醒我看謄本", "不要點那個，點旁邊的", "可以了", "好", "繼續",
             "幫我把這段話暫停鍵的說明寫清楚"]


@pytest.mark.parametrize("words", STOPS)
def test_said_while_it_works_these_stop_it(words):
    assert ii.stops_work_in_flight(words) in (ii.PAUSE, ii.CANCEL), words


@pytest.mark.parametrize("words", NOT_STOPS)
def test_these_are_not_a_stop_of_the_work(words):
    assert ii.stops_work_in_flight(words) == "", words


@pytest.fixture()
def running(monkeypatch):
    conv = "pause-test"
    cancellation.begin(conv) if hasattr(cancellation, "begin") else None
    monkeypatch.setattr(cancellation, "status", lambda c: {"state": cancellation.RUNNING, "generation": 1})
    asked = []
    monkeypatch.setattr(cancellation, "request_cancel", lambda c: asked.append(c))
    monkeypatch.setattr(cancellation, "note_interrupt", lambda c, kind: None)
    return conv, asked


def test_pause_while_a_task_runs_stops_it_and_runs_nothing_new(running):
    conv, asked = running
    out = ic.handle(conv, "暫停", modality="voice")
    assert out["is_interrupt"] and out["type"] == ic.PAUSE and not out["needs_followup_turn"]
    assert asked == [conv] and "暫停" in out["reply"]
    out = ic.handle(conv, "你不要再操作了", modality="voice")
    assert out["type"] == ic.CANCEL and not out["needs_followup_turn"]
    # 「不要點了」 is a stop; 「不要點」 alone stays a limit on how to go on.
    assert ic.handle(conv, "不要點了")["type"] == ic.CANCEL
    assert ic.handle(conv, "不要點")["type"] == ic.CONSTRAIN


def test_with_nothing_running_pause_keeps_its_other_meanings(monkeypatch):
    monkeypatch.setattr(cancellation, "status", lambda c: {"state": "idle", "generation": 0})
    out = ic.handle("idle-conv", "暫停")
    assert not out["is_interrupt"] and not out["handled"]           # the music route may pause what plays


def test_a_new_instruction_still_takes_over(running):
    conv, asked = running
    out = ic.handle(conv, "幫我查明天台北的天氣")
    assert out["type"] == ic.NEW_TASK and out["needs_followup_turn"]


# ── the orb's side ────────────────────────────────────────────────────────────────

def test_stop_words_are_sent_at_once_by_the_orb():
    from app.orb import voice_native as vn

    for words in ("暫停", "不要動", "你不要再操作了", "先這樣", "停停停"):
        assert vn._is_interrupt_turn(words), words
    assert not vn._is_interrupt_turn("暫停音樂") and not vn._is_interrupt_turn("幫我查天氣")


def _voice(monkeypatch, echo=True):
    from app.orb import voice_native as vn

    voice = vn.NativeVoice.__new__(vn.NativeVoice)
    voice._recent_dispatches = None
    voice._pending_uncertain_text, voice._pending_uncertain_t = "", 0.0
    voice._seen_utterance_ids, voice._seen_utterance_order = set(), __import__("collections").deque(maxlen=8)
    voice._last_sent_text = voice._last_sent_key = ""
    voice._last_sent_t = 0.0
    voice._last_voice_timing = None
    voice._last_submit_t = 0.0
    sent, logs = [], []
    voice._log = logs.append
    voice._set_active = lambda on: None
    voice.on_status = lambda s: None
    voice.on_text = lambda text, *a, **k: sent.append(text)
    monkeypatch.setattr(vn.voice_out, "is_recent_echo", lambda text: echo)
    return vn, voice, sent, logs


def test_the_owners_own_voice_is_not_thrown_away_as_an_echo(monkeypatch):
    vn, voice, sent, logs = _voice(monkeypatch)
    shown = []
    monkeypatch.setattr(vn.NativeVoice, "_dispatch_text",
                        lambda self, text, source, utterance_id="": shown.append(
                            (text, bool(getattr(self, "_owner_voice_now", False)))), raising=True)
    voice._send_heard("永久刪除", "voice", "u1", {"owner": True, "score": 0.554}, True)
    voice._send_heard("永久刪除", "voice", "u2", {"owner": None, "reason": "unsure", "score": 0.4}, True)
    assert shown == [("永久刪除", True), ("永久刪除", False)]
    assert voice._owner_voice_now is False and time.time() - voice._owner_spoke_at < 2


def test_the_echo_check_stands_for_a_voice_nobody_vouched_for(monkeypatch):
    vn, voice, sent, logs = _voice(monkeypatch)
    voice._owner_voice_now = False
    voice._dispatch_text("永久刪除", "voice")
    assert any("tts echo rejected" in line for line in logs)
    logs.clear()
    voice._owner_voice_now = True                     # vouched for: past the echo check
    try:
        voice._dispatch_text("永久刪除", "voice")
    except Exception:  # noqa: BLE001 - the rest of the send needs a whole orb; the check is what is tested
        pass
    assert not any("tts echo rejected" in line for line in logs)


def test_after_小言_speaks_the_owners_answer_needs_no_name(monkeypatch):
    from app.orb import voice_native as vn

    voice = vn.NativeVoice.__new__(vn.NativeVoice)
    voice._pending = []
    voice._speak_gen, voice._owner_barge, voice._owner_until = 0, False, 0.0
    unsure = {"owner": None, "reason": "unsure", "score": 0.394}
    # Nobody the voiceprint knows opened this exchange: the reply ending opens nothing.
    voice._owner_spoke_at = 0.0
    voice._reply_ended()
    assert not voice._owner_is_still_talking(unsure, "確定就用那個方式", 0.097)
    # The owner asked a moment ago; 小言's answer ends (or is cut off): the next words are theirs.
    voice._owner_spoke_at = time.time() - 25
    voice._reply_ended()
    assert voice._owner_is_still_talking(unsure, "確定就用那個方式", 0.097)
    assert not voice._owner_is_still_talking({"owner": None, "reason": "unsure", "score": 0.22}, "確定就用那個方式", 0.097)
