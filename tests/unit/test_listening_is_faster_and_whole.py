"""Owner, 2026-11-11: 「優化收音速度」.

Measured with the real listening loop and the real cloud recogniser, fed synthetic speech
at the microphone's pace (18 sentences each way; not a real microphone):

  last spoken sample -> words handed over   before  mean 2.3 s  (worst 3.5 s)
                                            after   mean 1.7 s  (worst 2.1 s)

Two causes. The recognition request takes ~1.3 s whatever is sent (a shorter word list
and trimmed audio changed nothing), and it left only when the 0.45 s pause was over: it
now leaves after 0.2 s of quiet and is dropped if the owner goes on. And any gap of
0.09 s inside a sentence closed the piece 0.45 s later, in the middle of a word - six
sentences came out as eight pieces, 「…提醒，健保費」 with 「我繳」 gone.
"""

from __future__ import annotations

import queue
import time
from concurrent import futures

import numpy as np
import pytest

from app.orb import voice_native as V
from app.voice import latency_metrics

SR = V.SR
BLOCK = int(SR * V.BLOCK_S)


def _tone(seconds: float, level: float = 0.2) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (level * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _quiet(seconds: float) -> np.ndarray:
    return np.random.default_rng(3).normal(0, 0.0012, int(seconds * SR)).astype(np.float32)


class _Mic:
    """A recording played to the loop; its clock is the samples handed over."""

    def __init__(self, *parts):
        self.audio = np.concatenate([_quiet(2.0), *parts, _quiet(1.6)])
        self.pos = 0

    def read(self, n):
        if self.pos >= len(self.audio):
            raise RuntimeError("end of the recording")
        chunk = self.audio[self.pos:self.pos + n]
        self.pos += n
        return np.pad(chunk, (0, n - len(chunk))).reshape(-1, 1), False


def _listen(tmp_path, monkeypatch, *parts, others=False, early=None):
    """Run the real loop over the recording. Returns the pieces handed on:
    [(audio, the early request that went with it)]."""
    monkeypatch.setenv("XIAOYAN_LIVE_STT", "0")
    voice = V.NativeVoice(str(tmp_path / "whisper_models"), "", lambda *a: None, lambda: "小言",
                          lambda s: None, require_wake=lambda: False)
    voice._log = lambda msg: None
    voice._run, voice._run_id = True, 1
    voice._stt_q = queue.Queue()
    if others:
        voice._others_until = time.time() + 3600
    mic = _Mic(*parts)
    pieces = []
    monkeypatch.setattr(voice, "_submit", lambda audio, dur, peak, live_token=0, early=None, **timing:
                        pieces.append((audio, early)))
    monkeypatch.setattr(voice, "_speculate", early or (lambda frames, peak, np_: None))
    monkeypatch.setattr(V.voice_out, "is_speaking", lambda: False)
    monkeypatch.setattr(V.voice_out, "echo_guard_active", lambda: False)
    start = time.time()
    monkeypatch.setattr(V.time, "time", lambda: start + mic.pos / SR)
    with pytest.raises(RuntimeError):
        voice._listen(mic, np, 1)
    return voice, pieces


def _loud_seconds(audio) -> float:
    return float(np.count_nonzero(np.abs(audio) > 0.05)) / SR


# ── a sentence stays one piece ───────────────────────────────────────────

def test_the_small_gaps_inside_a_sentence_do_not_cut_it(tmp_path, monkeypatch):
    said = (_tone(0.6), _quiet(0.12), _tone(0.5), _quiet(0.15), _tone(0.7), _quiet(0.21), _tone(0.4))
    _voice, pieces = _listen(tmp_path, monkeypatch, *said)
    assert len(pieces) == 1, "a gap of 0.09 s used to close the piece 0.45 s later, mid-word"
    assert _loud_seconds(pieces[0][0]) == pytest.approx(_loud_seconds(np.concatenate(said)), abs=0.02)


def test_a_pause_shorter_than_the_one_that_closes_a_piece_is_inside_the_sentence(tmp_path, monkeypatch):
    said = (_tone(0.8), _quiet(0.33), _tone(0.9))
    _voice, pieces = _listen(tmp_path, monkeypatch, *said)
    assert len(pieces) == 1, "0.45 s is the room a sentence has for its own pauses"
    assert _loud_seconds(pieces[0][0]) == pytest.approx(_loud_seconds(np.concatenate(said)), abs=0.02)


def test_a_real_pause_cuts_at_the_pause_and_loses_nothing(tmp_path, monkeypatch):
    first, second = _tone(0.8), _tone(0.9)
    _voice, pieces = _listen(tmp_path, monkeypatch, first, _quiet(0.6), second)
    assert len(pieces) == 2
    assert _loud_seconds(pieces[0][0]) == pytest.approx(_loud_seconds(first), abs=0.02), \
        "none of what follows is in it"
    assert _loud_seconds(pieces[1][0]) == pytest.approx(_loud_seconds(second), abs=0.02), \
        "and what follows is whole"


def test_a_sentence_ends_as_soon_as_before_when_nothing_follows(tmp_path, monkeypatch):
    _voice, pieces = _listen(tmp_path, monkeypatch, _tone(1.0))
    assert len(pieces) == 1
    tail = len(pieces[0][0]) / SR - V.PREROLL_S - 1.0
    assert tail == pytest.approx(V.SILENCE_HANG_S, abs=0.07)


@pytest.mark.parametrize("after", [
    (_quiet(0.15), _tone(0.05, 0.2)),                 # a tap: loud, gone at once
    (_quiet(0.15), _tone(0.2, 0.012)),                # a fan: lasts, far below the voice
])
def test_a_tap_or_a_fan_after_the_last_word_does_not_keep_the_piece_open(tmp_path, monkeypatch, after):
    _voice, pieces = _listen(tmp_path, monkeypatch, _tone(1.0), *after)
    assert len(pieces) == 1
    assert len(pieces[0][0]) / SR <= V.PREROLL_S + 1.0 + V.SILENCE_HANG_S + 0.1


def test_with_someone_else_in_the_room_the_piece_closes_as_it_always_did(tmp_path, monkeypatch):
    said = (_tone(0.6), _quiet(0.12), _tone(0.5), _quiet(0.15), _tone(0.7))
    _voice, quiet_room = _listen(tmp_path, monkeypatch, *said)
    _voice, busy_room = _listen(tmp_path, monkeypatch, *said, others=True)
    assert len(quiet_room) == 1 and len(busy_room) >= 2


@pytest.mark.parametrize("back,share,same", [
    (0.09, 0.6, True),
    (0.12, 0.4, True),
    (0.06, 0.9, False),        # has not lasted yet
    (0.30, 0.3, False),        # too soft to be the speaker
])
def test_what_counts_as_the_sentence_going_on(back, share, same):
    assert V._speech_came_back(back_s=back, back_peak=share * 0.05, level=0.05) is same


def test_one_loud_bump_does_not_decide_what_the_speakers_level_is(tmp_path, monkeypatch):
    """The bar was a share of the piece's LOUDEST block: one bump of the microphone put it
    above the rest of the sentence, and every small gap then split the piece."""
    said = (_tone(0.03, 0.9), _tone(0.6, 0.1), _quiet(0.12), _tone(0.5, 0.1), _quiet(0.15), _tone(0.6, 0.1))
    _voice, pieces = _listen(tmp_path, monkeypatch, *said)
    assert len(pieces) == 1


def test_a_quieter_voice_across_the_room_does_not_keep_the_piece_open(tmp_path, monkeypatch):
    """Someone else, a third as loud as the speaker, starts as the speaker stops."""
    _voice, pieces = _listen(tmp_path, monkeypatch, _tone(1.0, 0.2), _quiet(0.15), _tone(1.5, 0.06))
    assert len(pieces[0][0]) / SR <= V.PREROLL_S + 1.0 + V.SILENCE_HANG_S + 0.1, \
        "the speaker's piece closed on time, without the other voice"


def test_the_lead_of_the_next_piece_is_never_older_than_the_piece_before_it(tmp_path, monkeypatch):
    """The pre-roll is not filled while someone speaks: left alone at a close, the piece
    that began right after got a third of a second of audio from BEFORE the last piece."""
    marker = _tone(0.3, 0.004)                        # too soft to be speech: it sits in the pre-roll
    _voice, pieces = _listen(tmp_path, monkeypatch, marker, _tone(0.8), _quiet(0.75), _tone(0.8))
    assert len(pieces) == 2
    second = pieces[1][0]
    lead = second[:int(np.argmax(np.abs(second) > 0.05))]         # what comes before its first sound
    assert 0.05 < len(lead) / SR <= 0.75 - V.SILENCE_HANG_S + 0.05, "only what was heard since the close"
    assert float(np.sqrt(np.mean(lead ** 2))) < 0.002, "the marker from before the first piece is not in it"


def test_others_are_talking_after_a_stranger_or_while_something_plays(tmp_path):
    voice = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None)
    assert voice._others_are_talking() is False
    voice._others_until = time.time() + 5
    assert voice._others_are_talking() is True
    voice._others_until = 0.0
    voice.media_playing = lambda: True
    voice._others_checked = (0.0, False)
    assert voice._others_are_talking() is True


# ── recognition leaves before the pause is over ──────────────────────────

class _Early:
    def __init__(self, samples):
        self.samples, self.cancel = samples, V.threading.Event()


def test_the_request_leaves_once_the_quiet_has_lasted_a_fifth_of_a_second(tmp_path, monkeypatch):
    sent = []

    def speculate(frames, peak, np_):
        sent.append(_Early(sum(len(f) for f in frames)))
        return sent[-1]

    _voice, pieces = _listen(tmp_path, monkeypatch, _tone(1.0), early=speculate)
    assert len(sent) == 1 and pieces[0][1] is sent[0], "it goes on with the sentence it heard"
    lead = (len(pieces[0][0]) - sent[0].samples) / SR
    assert lead == pytest.approx(V.SILENCE_HANG_S - V.SPECULATE_AFTER_S, abs=0.07)
    assert not sent[0].cancel.is_set()


def test_the_early_request_is_dropped_when_the_owner_goes_on(tmp_path, monkeypatch):
    sent = []

    def speculate(frames, peak, np_):
        sent.append(_Early(sum(len(f) for f in frames)))
        return sent[-1]

    monkeypatch.setattr(V.NativeVoice, "_drop_speculation",
                        lambda self, spec, why="": spec and spec.cancel.set())
    _voice, pieces = _listen(tmp_path, monkeypatch, _tone(1.0), _quiet(0.26), _tone(0.8), early=speculate)
    assert len(pieces) == 1 and len(sent) == 2
    assert sent[0].cancel.is_set(), "what left at the first pause is not the sentence"
    assert pieces[0][1] is sent[1] and not sent[1].cancel.is_set()


def test_a_cough_is_not_worth_a_request(tmp_path, monkeypatch):
    sent = []
    _listen(tmp_path, monkeypatch, _tone(0.4), early=lambda frames, peak, np_: sent.append(1))
    assert sent == []


def _voice(tmp_path):
    voice = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None,
                          require_wake=lambda: False)
    voice._log = lambda msg: None
    return voice


def _spec(result, samples=32000, asks_cloud=True):
    spec = V._Speculation(samples)
    spec.asks_cloud = asks_cloud
    spec.decided.set()
    spec.future = futures.Future()
    spec.future.set_result(result)
    return spec


HEARD = {"ok": True, "text": "幫我打開YouTube", "normalized_transcript": "幫我打開YouTube",
         "avg_lp": -0.25, "no_sp": 0.05, "confidence": 0.9, "source": "dedicated:gemini_cloud_stt",
         "reason": "ok", "latency_s": 1.2, "candidates": []}


def test_the_early_answer_is_the_sentences_answer_and_no_second_request_is_made(tmp_path, monkeypatch):
    voice = _voice(tmp_path)
    asked = []
    monkeypatch.setattr(voice, "_submit_stt", lambda kind, fn, audio: asked.append(kind))
    monkeypatch.setattr(voice, "_stt_candidate_ready", lambda result, peak: True)
    monkeypatch.setattr(voice, "_choose_stt_result", lambda results, peak: results[0])
    audio = np.zeros(32000 + int(0.25 * SR), dtype=np.float32)
    out = voice._run_stt_race(audio, 0.08, early=_spec(HEARD))
    assert out["text"] == "幫我打開YouTube" and "dedicated" not in asked
    assert voice._last_stt_race["early_lead_s"] is not None


@pytest.mark.parametrize("make", [
    lambda: _spec(HEARD, samples=32000 - int(1.0 * SR)),       # heard much less than the sentence
    lambda: _spec(HEARD, samples=32000 + int(0.5 * SR)),       # heard more: not this sentence
    lambda: _spec(None, asks_cloud=False),                     # nothing was sent
])
def test_an_early_request_that_did_not_hear_this_sentence_is_not_used(tmp_path, make):
    voice = _voice(tmp_path)
    spec = make()
    assert voice._speculated_future(spec, np.zeros(32000, dtype=np.float32)) is None
    assert spec.cancel.is_set()


def test_a_called_off_request_is_not_used(tmp_path):
    voice = _voice(tmp_path)
    spec = _spec(HEARD)
    spec.cancel.set()
    assert voice._speculated_future(spec, np.zeros(32000, dtype=np.float32)) is None
    assert voice._speculated_future(None, np.zeros(10, dtype=np.float32)) is None


@pytest.mark.parametrize("verdict,awake,free,sent", [
    ({"owner": True, "score": 0.6}, False, False, True),
    ({"owner": None, "reason": "no_profile"}, False, False, True),
    ({"owner": False, "score": 0.1}, True, False, False),          # not the owner: nothing leaves
    ({"owner": None, "reason": "unsure"}, False, False, False),    # heard on this computer first
    ({"owner": None, "reason": "unsure"}, True, False, True),      # inside a conversation
    ({"owner": True, "score": 0.6}, True, True, False),            # a free key's minute is not spent on it
])
def test_the_early_request_follows_the_same_rules_as_the_sentence(tmp_path, monkeypatch, verdict, awake, free, sent):
    from app.agent import model_availability

    voice = _voice(tmp_path)
    voice._model = object()                       # a recogniser on this computer
    voice._awake_until = time.time() + (600 if awake else -1)
    asked = []
    monkeypatch.setattr(model_availability, "is_free_key", lambda provider: free)
    monkeypatch.setattr(V.stt_registry, "dedicated_provider",
                        lambda: type("P", (), {"available": lambda self: True, "name": "p"})())
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: verdict)
    monkeypatch.setattr(voice, "_dedicated_transcribe_result",
                        lambda audio, provider=None, cancel_event=None, early=False: asked.append(early) or HEARD)
    spec = V._Speculation(16000)
    out = voice._speculation_work(spec, np.full(16000, 0.1, dtype=np.float32), 0.1)
    assert asked == ([True] if sent else []), "and it asks as a head start: once, no second ear"
    assert spec.asks_cloud is sent and spec.decided.is_set()
    assert (out is HEARD) is sent


def test_resting_or_enrolling_sends_nothing_early(tmp_path):
    voice = _voice(tmp_path)
    frames = [np.full(BLOCK, 0.1, dtype=np.float32)] * 30
    voice._standby = True
    assert voice._speculate(frames, 0.1, np) is None
    voice._standby = False
    voice._enroll = {"need": 3}
    assert voice._speculate(frames, 0.1, np) is None


def test_the_cloud_recognisers_time_and_the_head_start_are_recorded(monkeypatch):
    kept = []
    monkeypatch.setattr(latency_metrics, "_append", lambda row: kept.append(row))
    latency_metrics.record_recognition(
        success=True, timing={"queue_wait_s": 0.05, "stt_elapsed_s": 1.1},
        race={"early_lead_s": 0.26, "results": [
            {"source": "dedicated:gemini_cloud_stt", "latency_s": 1.3},
            {"source": "local", "latency_s": 2.0}]},
        source="dedicated:gemini_cloud_stt", capture_mode="physical_mic")
    metrics = kept[0]["metrics"]
    assert metrics["cloud_stt_ms"] == 1300.0, "it was never kept: the source is 「dedicated:…」"
    assert metrics["stt_early_lead_ms"] == 260.0 and metrics["local_stt_ms"] == 2000.0


def test_someone_who_talks_on_and_on_is_cut_at_a_pause_not_wherever_the_limit_falls(tmp_path, monkeypatch):
    """Short gaps no longer close a piece, so a long stretch of talk reached the limit on a
    piece's length and was cut in the middle of a word. Near the limit it takes the next gap."""
    talk = []
    for _ in range(12):
        talk += [_tone(0.9), _quiet(0.15)]
    _voice, pieces = _listen(tmp_path, monkeypatch, *talk)
    assert len(pieces) >= 2
    for audio, _early in pieces:
        assert float(np.abs(audio[-int(0.05 * SR):]).max()) < 0.05, "every piece ends in quiet"
    total = sum(_loud_seconds(audio) for audio, _early in pieces)
    assert total == pytest.approx(_loud_seconds(np.concatenate(talk)), abs=0.05), "and nothing is lost"
