"""Owner, 2026-11-11: 「有的人講話快有的講話慢有辦法適應嗎？」.

A sentence closed after the same 0.45 s of quiet for everyone. Measured through the real
listening loop with Windows' own voice at three speeds (twelve sentences each):

  quick (7.7 beats a second)     closed 0.46 s after the last sound -> 0.34 s
  ordinary (4.4)                 unchanged
  slow (2.3), stopping 0.55 s    35 pieces for 12 sentences -> 14, closing after 0.72 s
  twice inside each sentence

An independent review the same day found the first version could be taught by a click or
by another voice, kept one copy per process, and fed on itself; those are tested here.
"""

from __future__ import annotations

import queue
import time

import numpy as np
import pytest

from app.orb import voice_native as V
from app.tools import learned, registry
from app.voice import speaking_pace

SR = V.SR
OWNER = {"owner": True, "score": 0.6}
SAID = "幫我查一下明天台北的天氣好嗎"          # fourteen beats


def _teach(rate: float, sentences: int = 10) -> None:
    for _ in range(sentences):
        assert speaking_pace.note_sentence("字" * 18, 18 / rate) == pytest.approx(rate)


# ── what is measured ─────────────────────────────────────────────────────

@pytest.mark.parametrize("text,beats", [
    ("幫我查民生街的實價登錄", 11),
    ("幫我開啟 YouTube 播放工作音樂", 12),       # YouTube: two beats
    ("把這份資料整理成 PDF", 11),                # PDF: three letters said one by one
    ("明天下午3點提醒我", 9),
    ("OK", 2), ("", 0),
])
def test_how_many_beats_it_takes_to_say_something(text, beats):
    assert speaking_pace.units(text) == beats


@pytest.mark.parametrize("text,span", [
    ("好", 0.3),                      # a word is no measure of a rate
    ("幫我查一下明天的天氣", 0.2),     # ten beats in a fifth of a second: not this sentence's time
    ("幫我查一下明天的天氣", 30.0),    # nor this
    ("幫我查一下明天的天氣", 0.0),
])
def test_what_is_no_measure_of_a_rate_teaches_nothing(text, span):
    assert speaking_pace.note_sentence(text, span) is None
    assert speaking_pace.scale() == 1.0


def test_nothing_changes_until_enough_sentences_have_been_heard():
    _teach(7.5, sentences=speaking_pace.MIN_SENTENCES - 1)
    assert speaking_pace.rate() is None and speaking_pace.scale() == 1.0
    assert speaking_pace.describe() == ""
    _teach(7.5, sentences=1)
    assert speaking_pace.scale() < 1.0


@pytest.mark.parametrize("rate,scale", [
    (7.5, 0.7), (6.0, 0.75), (3.0, 1.5), (2.0, 1.6),
    # Near the usual rate nothing changes: 4.5 is a reference, not a measurement of anyone,
    # and being a little off it must not make everybody's pause longer.
    (5.2, 1.0), (4.5, 1.0), (3.9, 1.0),
])
def test_the_waits_follow_the_rate_within_bounds(rate, scale):
    _teach(rate)
    assert speaking_pace.scale() == pytest.approx(scale, abs=0.01)


def test_a_pace_can_change_only_the_newest_sentences_count():
    _teach(3.0, sentences=speaking_pace.KEEP)
    _teach(6.0, sentences=speaking_pace.KEEP)
    assert speaking_pace.scale() == pytest.approx(0.75, abs=0.01)


def test_being_cut_short_stretches_the_waits_and_clean_sentences_ease_them_back():
    for _ in range(3):
        speaking_pace.note_cut_short()
    assert speaking_pace.scale() == pytest.approx(1.08 ** 3, abs=0.01)
    for _ in range(30):
        speaking_pace.note_cut_short()
    assert speaking_pace.scale() == pytest.approx(speaking_pace.STRETCH_MAX, abs=0.01), "bounded"
    for _ in range(20):
        speaking_pace.note_clean()                 # any clean sentence, however short
    assert speaking_pace.scale() < 1.0 + (speaking_pace.STRETCH_MAX - 1.0) * 0.6
    for _ in range(200):
        speaking_pace.note_clean()
    assert speaking_pace.scale() == 1.0, "it does not stay stretched for good"


def test_it_is_kept_as_numbers_and_read_again_after_a_restart():
    _teach(6.0)
    speaking_pace.note_cut_short()
    kept = speaking_pace._path().read_text(encoding="utf-8")
    assert "字" not in kept, "no words are kept, only rates"
    before = speaking_pace.scale()
    speaking_pace.reset_for_tests()                # a new process
    assert speaking_pace.scale() == before


def test_forgetting_in_one_process_is_forgetting_in_the_other():
    """The orb learns and the server forgets. With one copy per process the server said
    「forgotten」 and the orb wrote everything back with its next sentence - or the server,
    having read the file before anything was learned, said there was nothing to forget."""
    assert speaking_pace.scale() == 1.0                    # the server looked first: nothing yet
    servers = dict(speaking_pace._STATE)
    speaking_pace.reset_for_tests()
    _teach(7.5)                                            # the orb learns
    orbs = dict(speaking_pace._STATE)

    speaking_pace._STATE.update(servers)                   # the server, with its old copy
    assert "偏快" in speaking_pace.describe(), "it reads what the orb learned"
    assert speaking_pace.forget() is True
    assert speaking_pace.describe() == ""

    speaking_pace._STATE.update(orbs)                      # the orb, which still remembers
    assert speaking_pace.scale() == 1.0, "and finds it was forgotten"
    assert speaking_pace.note_sentence("字" * 18, 18 / 7.5) is not None
    assert len(speaking_pace._load()["rates"]) == 1, "nothing forgotten came back with it"


def test_a_damaged_record_is_an_empty_one():
    speaking_pace._path().parent.mkdir(parents=True, exist_ok=True)
    speaking_pace._path().write_text("{not json", encoding="utf-8")
    speaking_pace.reset_for_tests()
    assert speaking_pace.scale() == 1.0 and speaking_pace.describe() == ""


# ── what it changes in the loop ──────────────────────────────────────────

def _tone(seconds: float, level: float = 0.2) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return (level * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _quiet(seconds: float) -> np.ndarray:
    return np.random.default_rng(3).normal(0, 0.0012, int(seconds * SR)).astype(np.float32)


class _Mic:
    def __init__(self, *parts):
        self.audio = np.concatenate([_quiet(2.0), *parts, _quiet(2.0)])
        self.pos = 0

    def read(self, n):
        if self.pos >= len(self.audio):
            raise RuntimeError("end of the recording")
        chunk = self.audio[self.pos:self.pos + n]
        self.pos += n
        return np.pad(chunk, (0, n - len(chunk))).reshape(-1, 1), False


def _listen(tmp_path, monkeypatch, *parts):
    """The real loop over a recording. -> [(audio, how long the saying took, when it began)]."""
    monkeypatch.setenv("XIAOYAN_LIVE_STT", "0")
    voice = V.NativeVoice(str(tmp_path / "whisper_models"), "", lambda *a: None, lambda: "小言",
                          lambda s: None, require_wake=lambda: False)
    voice._log = lambda msg: None
    voice._run, voice._run_id = True, 1
    voice._stt_q = queue.Queue()
    mic = _Mic(*parts)
    pieces = []
    start = time.time()
    monkeypatch.setattr(voice, "_submit", lambda audio, dur, peak, live_token=0, early=None, span=0.0, began=0.0:
                        pieces.append((audio, span, began - start)))
    monkeypatch.setattr(voice, "_speculate", lambda frames, peak, np_: None)
    monkeypatch.setattr(V.voice_out, "is_speaking", lambda: False)
    monkeypatch.setattr(V.voice_out, "echo_guard_active", lambda: False)
    monkeypatch.setattr(V.time, "time", lambda: start + mic.pos / SR)
    with pytest.raises(RuntimeError):
        voice._listen(mic, np, 1)
    return pieces


def _tail(audio, said_s: float) -> float:
    return len(audio) / SR - V.PREROLL_S - said_s


def test_a_quick_talker_does_not_wait_through_a_slow_talkers_pause(tmp_path, monkeypatch):
    usual = _tail(_listen(tmp_path, monkeypatch, _tone(1.0))[0][0], 1.0)
    _teach(7.5)
    quick = _tail(_listen(tmp_path, monkeypatch, _tone(1.0))[0][0], 1.0)
    assert usual == pytest.approx(0.45, abs=0.07)
    assert quick == pytest.approx(0.45 * 0.7, abs=0.07)


def test_a_slow_talkers_stop_to_think_no_longer_cuts_the_sentence(tmp_path, monkeypatch):
    said = (_tone(0.9), _quiet(0.55), _tone(0.8))
    assert len(_listen(tmp_path, monkeypatch, *said)) == 2, "at the usual pause it is two pieces"
    _teach(2.5)
    pieces = _listen(tmp_path, monkeypatch, *said)
    assert len(pieces) == 1
    assert _tail(pieces[0][0], 0.9 + 0.55 + 0.8) == pytest.approx(0.45 * 1.6, abs=0.07)


def test_the_loop_reports_what_the_saying_took_without_the_pauses_on_the_way(tmp_path, monkeypatch):
    """With the pauses counted, a longer wait let more of them into one piece, which read
    as a slower talker, which lengthened the wait again."""
    pieces = _listen(tmp_path, monkeypatch, _tone(1.2), _quiet(0.12), _tone(0.7), _quiet(0.3), _tone(0.6))
    assert len(pieces) == 1
    _audio, span, began = pieces[0]
    assert span == pytest.approx(1.2 + 0.12 + 0.7 + 0.6, abs=0.12), "the 0.3 s pause is not part of the saying"
    assert began == pytest.approx(2.0, abs=0.1), "and it began when the first sound came"


def test_the_microphone_loop_itself_teaches_nothing(tmp_path, monkeypatch):
    """It cannot know whose sound it hears: a click right after a sentence, or someone
    else going on, used to stretch the owner's waits."""
    _listen(tmp_path, monkeypatch, _tone(0.9), _quiet(0.75), _tone(0.8))
    _listen(tmp_path, monkeypatch, _tone(0.9), _quiet(0.3), _tone(0.5, 0.03), _quiet(0.4))
    assert speaking_pace.scale() == 1.0 and speaking_pace._load()["stretch"] == 1.0


# ── learned where it is known whose sentence it was ──────────────────────

def _voice(tmp_path):
    voice = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None)
    voice._log = lambda msg: None
    return voice


@pytest.mark.parametrize("verdict,addressed,resting,teaches", [
    (OWNER, True, False, True),
    ({"owner": None, "reason": "no_profile"}, True, False, True),     # no voiceprint recorded
    ({"owner": None, "reason": "unsure"}, True, False, False),        # might be someone else
    (OWNER, False, False, False),                                     # not said to 小言
    (OWNER, True, True, False),
])
def test_only_the_owners_own_sentences_teach_the_pace(tmp_path, verdict, addressed, resting, teaches):
    voice = _voice(tmp_path)
    voice._standby = resting
    for i in range(speaking_pace.MIN_SENTENCES):
        voice._piece_spans = {f"u{i}": (2.0, 100.0 + i * 30, False)}
        voice._learn_pace(f"u{i}", SAID, verdict, addressed, 102.5 + i * 30)
    assert (speaking_pace.rate() is not None) is teaches
    assert (voice._pace != 1.0) is teaches


def test_going_straight_on_after_the_owners_sentence_was_closed_stretches_the_wait(tmp_path):
    voice = _voice(tmp_path)
    voice._piece_spans = {"a": (1.0, 100.0, False), "b": (1.0, 102.0, False), "c": (1.0, 140.0, False)}
    voice._learn_pace("a", SAID, OWNER, True, 101.5)
    assert speaking_pace._load()["stretch"] == 1.0
    voice._learn_pace("b", SAID, OWNER, True, 103.5)          # began half a second after 「a」 closed
    assert speaking_pace._load()["stretch"] == pytest.approx(speaking_pace.STRETCH_STEP)
    voice._learn_pace("c", SAID, OWNER, True, 141.5)          # a new sentence, much later
    assert speaking_pace._load()["stretch"] < speaking_pace.STRETCH_STEP, "a clean one eases it"


def test_someone_else_going_on_after_the_owner_teaches_nothing(tmp_path):
    voice = _voice(tmp_path)
    voice._piece_spans = {"a": (1.0, 100.0, False), "b": (1.0, 102.0, False)}
    voice._learn_pace("a", SAID, OWNER, True, 101.5)
    voice._learn_pace("b", SAID, {"owner": None, "reason": "unsure"}, True, 103.5)
    assert speaking_pace._load()["stretch"] == 1.0


def test_short_commands_ease_the_stretch_too(tmp_path):
    for _ in range(4):
        speaking_pace.note_cut_short()
    before = speaking_pace._load()["stretch"]
    voice = _voice(tmp_path)
    voice._piece_spans = {"p": (0.4, 500.0, False)}
    voice._learn_pace("p", "暫停", OWNER, True, 501.0)
    assert speaking_pace._load()["stretch"] < before
    assert speaking_pace.rate() is None, "two beats are no measure of a rate"


def test_pieces_heard_as_one_teach_no_rate_but_show_the_owner_went_on(tmp_path):
    voice = _voice(tmp_path)
    voice._owner_verdict = lambda audio: {"owner": True}
    audio = np.zeros(SR, dtype=np.float32)

    voice._piece_spans = {"a": (1.0, 99.0, False), "b": (1.2, 100.3, False)}
    q = queue.Queue()
    q.put((audio, 1.0, 0.1, 101.9, 0, "b"))
    voice._join_queued_fragments((audio, 1.0, 0.1, 100.0, 0, "a"), q)
    assert voice._piece_spans == {"a": (0.0, 0.0, True)}, "「b」 began 0.3 s after 「a」 was closed"

    voice._piece_spans = {"a": (1.0, 99.0, False), "b": (1.2, 102.5, False)}
    q.put((audio, 1.0, 0.1, 104.0, 0, "b"))
    voice._join_queued_fragments((audio, 1.0, 0.1, 100.0, 0, "a"), q)
    assert voice._piece_spans == {}, "two and a half seconds later is another sentence"


# ── seen and taken back ──────────────────────────────────────────────────

def test_the_pace_is_said_in_what_was_learned_and_can_be_forgotten():
    _teach(7.0)
    text = learned.describe(learned.gather())
    assert "你講話的速度偏快（大約每秒 7.0 個字）" in text and "0.32 秒" in text
    assert "忘掉我講話的速度" in text
    out = registry.dispatch("learned_review", {"action": "forget", "kind": "pace"})
    assert out.success and speaking_pace.scale() == 1.0
    assert "講話的速度" not in learned.describe(learned.gather())
    assert registry.dispatch("learned_review", {"action": "forget", "kind": "pace"}).success is False


def test_asking_about_the_pace_brings_the_tool():
    from app.agent import tool_selection

    assert tool_selection._WORD_EVIDENCE["learned"].search("忘掉我講話的速度")
    assert tool_selection._WORD_EVIDENCE["learned"].search("你覺得我講話快嗎")


@pytest.mark.parametrize("began,closed,straight_on", [
    (100.3, 100.0, True),          # a third of a second after the close
    (99.8, 100.0, True),           # carried over: the sound came back just before it
    (100.9, 100.0, False),         # a new sentence
    (40.0, 100.0, False),          # clocks that do not belong together
])
def test_what_counts_as_going_straight_on(began, closed, straight_on):
    assert V._went_straight_on(began, closed) is straight_on
