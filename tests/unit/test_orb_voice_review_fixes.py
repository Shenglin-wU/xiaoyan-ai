"""Confirmed voice bugs from the orb review (2026-09-24), one test per root cause.

No microphone, no audio, no network: the capture loop reads a scripted stream, the
recognisers are stubbed, and the voiceprint embeds a number instead of a voice.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from app.orb import live_stt
from app.orb import voice_native as V
from app.voice import voiceprint as vp

BLOCK = int(V.SR * V.BLOCK_S)


def _frame(level: float):
    """One 30 ms block whose RMS is ``level`` (a square wave: rms == amplitude)."""
    wave = np.full(BLOCK, level, dtype=np.float32)
    wave[::2] *= -1
    return wave.reshape(-1, 1)


class _Stream:
    """Scripted microphone: calibration frames, then (level, speaking) steps."""

    def __init__(self, steps, calibration=34):
        self.frames = [(0.001, False)] * calibration + list(steps)
        self.i = 0

    @property
    def speaking(self) -> bool:
        return self.frames[max(0, self.i - 1)][1] if self.i else False

    def read(self, _n):
        if self.i >= len(self.frames):
            raise EOFError("script over")
        level, _speaking = self.frames[self.i]
        self.i += 1
        return _frame(level), False


class _Live:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.ready = False
        self.begun, self.pushed, self.finished = [], [], []

    def begin(self):
        self.begun.append(1)
        return len(self.begun)

    def push(self, token, pcm):
        self.pushed.append(token)

    def finish(self, token):
        self.finished.append(token)

    def stop(self):
        pass


def _voice(tmp_path, name="小言", **kw):
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", lambda t, uid="": sent.append(t), lambda: name,
                       lambda s: None, require_wake=lambda: True, **kw)
    return nv, sent


def _run_listen(nv, stream, monkeypatch):
    stops = []
    monkeypatch.setattr(V.voice_out, "is_speaking", lambda: stream.frames[stream.i - 1][1]
                        if stream.i else False)
    monkeypatch.setattr(V.voice_out, "echo_guard_active", lambda: False)
    monkeypatch.setattr(V.voice_out, "stop", lambda **k: stops.append(k))
    nv._run = True
    with pytest.raises(EOFError):
        nv._listen(stream, np)
    return stops


# ── 1. a late barge-in verdict belongs to the reply it was about ────────────────

def test_a_barge_verdict_that_arrives_after_its_reply_does_not_stop_the_next(tmp_path,
                                                                           monkeypatch):
    nv, _sent = _voice(tmp_path)
    nv._live_stt = _Live(enabled=False)
    submitted = []
    monkeypatch.setattr(nv, "_submit", lambda *a, **k: submitted.append(a))
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": True, "score": 0.8})
    checks = []                            # the voiceprint check, held until we say
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(
                            start=lambda: checks.append(target)))
    reply_a = [(0.03, True)] * 25          # someone talks softly over reply A
    gap = [(0.001, False)] * 5             # reply A ends before the verdict is back
    reply_b = [(0.001, True)] * 10         # reply B: nobody says anything
    stream = _Stream(reply_a + gap + reply_b)
    first_b = len(stream.frames) - len(reply_b) + 1

    stops = []

    def speaking():
        if stream.i == first_b and checks:
            checks.pop(0)()                # verdict: the owner - but reply A is over
        return stream.frames[stream.i - 1][1] if stream.i else False

    monkeypatch.setattr(V.voice_out, "is_speaking", speaking)
    monkeypatch.setattr(V.voice_out, "echo_guard_active", lambda: False)
    monkeypatch.setattr(V.voice_out, "stop", lambda **k: stops.append(k))
    nv._run = True
    with pytest.raises(EOFError):
        nv._listen(stream, np)

    assert checks == [], "the voiceprint check started during reply A was answered"
    assert stops == [], "reply B was never interrupted"
    assert submitted == [], "the old interruption was not sent as a new command"
    assert nv._owner_barge_now() is False


def test_a_verdict_during_its_own_reply_still_interrupts(tmp_path, monkeypatch):
    nv, _sent = _voice(tmp_path)
    nv._live_stt = _Live(enabled=False)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": True, "score": 0.8})
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=target))
    stops = _run_listen(nv, _Stream([(0.03, True)] * 25), monkeypatch)
    assert stops, "the owner talking over the reply stops it"


# ── 2. resting: nothing leaves the machine ──────────────────────────────────────

def test_resting_never_starts_live_transcription(tmp_path, monkeypatch):
    nv, _sent = _voice(tmp_path)
    nv._live_stt = live = _Live(enabled=True)
    monkeypatch.setattr(nv, "_submit", lambda *a, **k: None)
    nv._standby = True
    _run_listen(nv, _Stream([(0.05, False)] * 40), monkeypatch)
    assert live.begun == [] and live.pushed == [], "room speech was streamed while resting"

    nv._standby = False
    _run_listen(nv, _Stream([(0.05, False)] * 40), monkeypatch)
    assert live.begun, "awake, live transcription still runs"


def test_resting_without_a_local_recogniser_uploads_nothing_and_says_so(tmp_path, monkeypatch):
    asked = []

    class Cloud:
        name = "dedicated:test"

        @staticmethod
        def available():
            asked.append("dedicated")
            return True

    from app.voice.stt import registry as stt_registry

    monkeypatch.setattr(stt_registry, "dedicated_provider", lambda: Cloud())
    monkeypatch.setattr(V.cloud_stt, "available", lambda: asked.append("gemini") or True)
    statuses = []
    nv = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "小言", statuses.append)
    nv._live_stt = _Live(enabled=True)
    nv._live_stt.ready = True
    nv._standby = True
    nv._model = None
    out = nv._transcribe_audio(np.zeros(1600, dtype=np.float32), 0.05, live_token=3)
    assert out["ok"] is False and asked == []
    nv._mark_unclear(out.get("reason", ""))
    assert statuses[-1] == V.NativeVoice.STANDBY_DEAF_STATUS
    assert "只聽名字" not in statuses[-1]


# ── 3. rest is the owner's word ─────────────────────────────────────────────────

def _stt(text):
    return {"ok": True, "text": text, "source": "dedicated:test", "avg_lp": -0.2,
            "no_sp": 0.05}


def _handled(tmp_path, monkeypatch, text, verdict, *, media=False):
    rested = []
    nv, sent = _voice(tmp_path, media_playing=lambda: media)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: dict(verdict))
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: _stt(text))
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "enter_standby", lambda **k: rested.append(True))
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    nv._handle(np.full(32000, 0.05, dtype=np.float32), 2.0, 0.08)
    return rested, sent


@pytest.mark.parametrize("words", ["不用了", "可以了", "沒事了", "安靜"])
def test_a_voice_from_a_video_cannot_put_xiaoyan_to_rest(tmp_path, monkeypatch, words):
    rested, sent = _handled(tmp_path, monkeypatch, words, {"owner": None}, media=True)
    assert rested == [] and sent == []


def test_the_owner_or_the_name_can(tmp_path, monkeypatch):
    rested, _ = _handled(tmp_path, monkeypatch, "小言不用了", {"owner": None}, media=True)
    assert rested == [True], "the name puts it to rest, even while something plays"
    rested, _ = _handled(tmp_path, monkeypatch, "不用了", {"owner": True, "score": 0.7})
    assert rested == [True], "the voice the voiceprint is sure of"
    rested, _ = _handled(tmp_path, monkeypatch, "不用了", {"owner": True, "score": 0.5},
                         media=True)
    assert rested == [], "while media plays, the name or a voice the voiceprint is very sure of"
    # 2026-11-27: the owner's own 「待機」 was refused three times with music on (0.57-0.61);
    # a voice through the speakers scores far lower (0.07-0.22 measured).
    rested, _ = _handled(tmp_path, monkeypatch, "不用了", {"owner": True, "score": 0.7},
                         media=True)
    assert rested == [True]


# ── 4. the rest of a held sentence needs no name ────────────────────────────────

def test_the_second_half_of_a_paused_sentence_is_kept(tmp_path, monkeypatch):
    nv, sent = _voice(tmp_path)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": None})
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    audio = np.full(32000, 0.05, dtype=np.float32)
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: _stt("小言幫我把今天的股票狀況"))
    nv._handle(audio, 2.0, 0.08, utterance_id="u1")
    assert sent == [] and nv._pending, "the first half waits for the rest"
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: _stt("打開給我看"))
    nv._handle(audio, 1.2, 0.08, utterance_id="u2")
    nv._stt_q = None
    nv._pending_t = time.time() - (V.MERGE_MAX_S + 1.0)      # quiet after the sentence
    nv._pending_first_t = time.time() - (V.MERGE_MAX_S + 1.0)
    nv._maybe_dispatch_pending()
    assert len(sent) == 1, sent
    assert "股票狀況" in sent[0] and "給我看" in sent[0], "one sentence, both halves"


def test_without_a_held_half_a_sentence_still_needs_the_name(tmp_path, monkeypatch):
    nv, sent = _voice(tmp_path)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": None})
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: _stt("打開給我看"))
    nv._handle(np.full(32000, 0.05, dtype=np.float32), 1.2, 0.08)
    assert sent == []


# ── 5. only the name that was CALLED is removed ─────────────────────────────────

def test_the_name_is_stripped_only_where_it_was_called():
    assert V._strip_wake_name("小言，幫我查一下小燕子這部劇的演員", "小言") == \
        "幫我查一下小燕子這部劇的演員"
    assert V._strip_wake_name("嘿 小言 幫我查天氣", "小言") == "幫我查天氣"
    assert V._strip_wake_name("小燕 幫我截圖", "小言") == "幫我截圖"
    assert V._strip_wake_name("幫我查天氣，小言", "小言") == "幫我查天氣"
    assert V._strip_wake_name("幫我查曉言的資料", "小言") == "幫我查曉言的資料"


def test_a_sound_alike_inside_a_sentence_does_not_call_the_name(tmp_path):
    nv, _ = _voice(tmp_path)
    assert nv._woke("小燕幫我查") is True
    assert nv._woke("嘿，小燕，幫我查") is True
    assert nv._woke("幫我查一下小燕子這部劇") is False
    assert nv._woke("幫我查天氣，小言") is True, "the name itself counts anywhere"


# ── 6. with the name, the owner across the room is heard ────────────────────────

@pytest.fixture
def cosine_embed(monkeypatch):
    def embed(audio, sample_rate=16000):
        c = float(np.asarray(audio)[0])
        v = np.zeros(192, dtype=np.float32)
        v[0], v[1] = c, float(np.sqrt(max(0.0, 1 - c * c)))
        return v
    monkeypatch.setattr(vp, "embed", embed)
    monkeypatch.setattr(vp, "engine_available", lambda: True)
    monkeypatch.setattr(vp, "model_path", lambda: "model.onnx")
    yield
    vp.forget()


def _clip(c, seconds=2.0):
    return np.full(int(16000 * seconds), c, dtype=np.float32)


def test_the_name_said_across_the_room_is_accepted_from_0_28(cosine_embed, tmp_path,
                                                           monkeypatch):
    vp.enroll([_clip(1.0), _clip(1.0)])
    nv, sent = _voice(tmp_path, name="FRIDAY")
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    monkeypatch.setattr(nv, "_transcribe_audio",
                        lambda *a, **k: _stt("FRIDAY幫我把音量調到三十"))
    nv._handle(_clip(0.30), 2.0, 0.09)
    assert sent and "音量" in sent[-1], "0.30 with the name: the owner across the room"
    assert vp.load_profile().get("learned"), "and it is learned, so it stops being unsure"
    vp.reset_learned()                     # score the next voices against the recording
    sent.clear()
    nv._handle(_clip(0.24), 2.0, 0.09)
    assert sent == [], "0.24 is the room's other voices, name or not"
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: _stt("幫我把音量調到三十"))
    nv._owner_until = 0.0
    nv._handle(_clip(0.30), 2.0, 0.09)
    assert sent == [], "without the name the old rule stands"
    assert vp.NAME_SAID_ACCEPT_FROM == 0.28


# ── 9. an unconfirmed guess expires ─────────────────────────────────────────────

def test_an_old_please_confirm_expires(tmp_path, monkeypatch):
    nv, sent = _voice(tmp_path)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": True, "score": 0.8})
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: _stt("確認"))
    nv._pending_uncertain_text = "把檔案都刪掉"
    nv._pending_uncertain_t = time.time() - (V.UNCERTAIN_CONFIRM_TTL_S + 1)
    nv._handle(np.full(32000, 0.05, dtype=np.float32), 1.0, 0.08)
    assert "把檔案都刪掉" not in sent and nv._pending_uncertain_text == ""


# ── 10. a network failure is not unclear speech ─────────────────────────────────

@pytest.mark.parametrize("reason", ["ReadTimeout: timed out", "generate_429_interactions_429",
                                    "interactions_503_generate_500", "openai_429",
                                    "ConnectError", "RemoteProtocolError: closed"])
def test_provider_failures_are_not_blamed_on_the_speaker(tmp_path, monkeypatch, reason):
    statuses = []
    nv = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "小言", statuses.append)
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: {
        "ok": False, "text": "", "source": "dedicated", "reason": reason,
        "avg_lp": -9.0, "no_sp": 1.0})
    monkeypatch.setattr(V.latency_metrics, "record_recognition", lambda **k: None)
    nv._handle([], 0.8, 0.05, submitted_at=0.0)
    assert nv._unclear_count == 0
    assert "沒有辨識清楚" not in statuses[-1]


def test_unclear_speech_is_still_unclear():
    for reason in ("empty_transcript", "empty_local", "likely_background_noise", "no_speech"):
        assert V._is_infrastructure_reason(reason) is False, reason


# ── 11. a 把 clause with no verb waits ──────────────────────────────────────────

def test_a_ba_clause_without_its_verb_is_not_sent_on_the_pause(tmp_path):
    nv, sent = _voice(tmp_path)
    nv._stt_q = None
    nv._pending = ["幫我把今天的股票狀況"]
    nv._pending_utterance_ids = ["u1"]
    nv._pending_first_t = time.time()
    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.1)
    nv._maybe_dispatch_pending()
    assert sent == [] and nv._pending


# ── 18. a late live-transcript piece belongs to its own utterance ──────────────

def test_a_late_piece_is_not_the_next_utterances_subtitle(monkeypatch):
    monkeypatch.setattr(live_stt.live_voice, "available", lambda: True)
    shown = []
    t = live_stt.LiveInputTranscriber(shown.append)
    first = t.begin()
    t._open_activity(first)                # the sender opened utterance 1 at the server
    t._on_piece("幫我查")
    t.finish(first)
    second = t.begin()                     # the microphone moved on ...
    t._on_piece("天氣")                     # ... and utterance 1's tail arrives now
    assert shown == ["幫我查"], "the tail is not shown as utterance 2"
    assert t.result(second, timeout=0)["text"] == ""
    t._open_activity(second)
    t._on_piece("打開音樂")
    assert shown[-1] == "打開音樂"
    assert t.result(second, timeout=0)["text"] == "打開音樂"


# ── 19. a restart never runs two capture loops ─────────────────────────────────

def test_a_loop_from_before_a_restart_stops(tmp_path, monkeypatch):
    nv, _ = _voice(tmp_path)
    targets = []
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, name=None, daemon=True: SimpleNamespace(
                            start=lambda: targets.append(target), is_alive=lambda: True))
    nv.start()
    old_run = nv._run_id
    nv.stop()
    nv.start()                             # the old thread has not looked yet
    assert nv._running(nv._run_id) and not nv._running(old_run)

    handled = []
    monkeypatch.setattr(nv, "_handle", lambda *a: handled.append(a))
    import queue as _queue

    q = _queue.Queue()
    q.put(([], 0.5, 0.05, 0.0))
    nv._stt_worker(old_run, q)             # the old worker returns at once
    assert handled == [] and q.qsize() == 1


def test_stopping_ends_a_voiceprint_recording_honestly(tmp_path):
    nv, _ = _voice(tmp_path)
    done = []
    nv.start_enrollment(3, lambda n, need: None, done.append)
    nv.stop()
    assert done == [{"ok": False, "reason": "voice_stopped"}]


# ── 20/21. enrolment is one voice; the profile is replaced in one step ─────────

def test_enrolment_of_two_different_voices_is_refused(cosine_embed):
    with pytest.raises(ValueError, match="clips_disagree"):
        vp.enroll([_clip(1.0), _clip(1.0), _clip(0.2)])
    assert vp.load_profile() is None
    assert vp.enroll([_clip(1.0), _clip(0.9), _clip(0.95)])["clips"] == 3


def test_the_profile_file_is_never_written_in_place(cosine_embed, monkeypatch):
    from pathlib import Path

    written = []
    real = Path.write_text

    def spy(self, *a, **k):
        written.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", spy)
    vp.enroll([_clip(1.0), _clip(1.0)])
    vp.learn(vp.embed(_clip(0.6)))
    vp.reset_learned()
    assert written and "owner.json" not in written, "readers never see a half-written file"
    assert vp.load_profile()["embedding"]
