"""Owner, 2026-11-10 evening, from the installed copy:

「我講完話 但他只辨識到一半」 - 「幫我去中正路附近的實價登錄，我只」 went to work at the
pause after 「我只」, and 「要電梯大樓」 was dropped as a scrap heard over 小言's own voice.
「我講話他會繼續念句子 然後突然斷掉」 - a reply ran on for a second or two after the
owner began to talk over it.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.orb import voice_native as V

_STT = "dedicated:gemini_cloud_stt"


def _voice(tmp_path, monkeypatch, sent):
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None,
                          require_wake=lambda: True)
    monkeypatch.setattr(voice, "_dispatch_text", lambda text, source, utterance_id="": sent.append(text))
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": True, "score": 0.6})
    return voice


def _hear(voice, monkeypatch, said):
    monkeypatch.setattr(voice, "_transcribe_audio",
                        lambda *a, **k: {"ok": True, "text": said, "avg_lp": -0.2, "no_sp": 0.05, "source": _STT})
    voice._handle(np.full(32000, 0.3, dtype=np.float32), 2.0, 0.08)


def _quiet(voice):
    """The room has been quiet long enough: what was held goes out."""
    voice._speech_active = False
    voice._pending_t -= 5
    voice._pending_first_t -= 5
    voice._maybe_dispatch_pending()


@pytest.mark.parametrize("text,hangs", [
    ("幫我去中正路附近的實價登錄，我只", True),
    ("幫我查一下明天的天氣，但是", True),
    ("把這份報告寄給老闆，因為", True),
    ("幫我訂明天的餐廳我希望", True),
    ("幫我去中正路附近的實價登錄，我只要電梯大樓", False),
    ("幫我打開YouTube", False),
    ("我也", False),                       # too short to be a request left hanging
    ("這份報告是他寫的", False),
    ("明天提醒我打電話給你", False),
])
def test_a_clause_left_hanging_is_not_a_whole_sentence(text, hangs):
    assert V._unfinished_sentence(text) is hangs


def test_a_sentence_left_hanging_goes_out_with_its_end(tmp_path, monkeypatch):
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    _hear(voice, monkeypatch, "幫我去中正路附近的實價登錄，我只")
    assert sent == [], "held: the clause after the comma has only begun"
    _hear(voice, monkeypatch, "要電梯大樓的")
    _quiet(voice)
    assert len(sent) == 1 and sent[0].endswith("，我只要電梯大樓的"), sent


def test_a_piece_waits_when_the_owner_is_still_talking(tmp_path, monkeypatch):
    """Whatever the words: the owner was saying the rest while the piece was recognised."""
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    voice._speech_active = True
    voice._live_frames.extend(np.full(int(16000 * V.BLOCK_S), 0.2, dtype=np.float32) for _ in range(20))
    _hear(voice, monkeypatch, "幫我查中正路的實價登錄")
    assert sent == [], "the owner is still talking: nothing goes to work yet"
    voice._speech_active = False
    _hear(voice, monkeypatch, "只要電梯大樓")
    _quiet(voice)
    assert len(sent) == 1 and sent[0].replace("，", "").endswith("只要電梯大樓"), sent
    assert "中正路" in sent[0]


def test_someone_else_talking_does_not_hold_the_owners_sentence(tmp_path, monkeypatch):
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    _hear(voice, monkeypatch, "嗯")                      # nothing held, nothing pending
    sent.clear()
    voice._pending, voice._pending_utterance_ids = [], []
    voice._speech_active = True
    voice._live_frames.extend(np.full(int(16000 * V.BLOCK_S), 0.2, dtype=np.float32) for _ in range(20))
    verdicts = iter([{"owner": True, "score": 0.6},      # the sentence itself
                     {"owner": False, "score": 0.08}])   # who is talking now: not the owner
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: next(verdicts, {"owner": False, "score": 0.08}))
    _hear(voice, monkeypatch, "幫我查中正路的實價登錄")
    assert sent == ["幫我查中正路的實價登錄"]


def test_music_playing_does_not_hold_a_sentence(tmp_path, monkeypatch):
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    voice.media_playing = lambda: True
    voice._speech_active = True
    assert voice._more_is_coming() is False


def test_a_voice_like_the_owners_over_a_reply_stops_it(tmp_path, monkeypatch):
    """Mixed with 小言's own voice the owner scores under 0.45; 小言's voice alone scores
    0.07 (max 0.22 measured), so 0.35 over a reply is the owner."""
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=target))
    frames = [np.full(int(16000 * V.BLOCK_S), 0.1, dtype=np.float32) for _ in range(14)]   # 0.42 s

    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": None, "score": 0.38, "reason": "unsure"})
    voice._maybe_owner_interrupting(frames, np)
    assert voice._owner_barge is True

    for verdict in ({"owner": None, "score": 0.22, "reason": "unsure"},            # its own voice / the room
                    {"owner": False, "score": 0.4, "reason": "closer_to_a_known_stranger"},
                    {"owner": False, "score": 0.07}):
        voice._owner_barge, voice._barge_checked_at = False, 0.0
        monkeypatch.setattr(voice, "_owner_verdict", lambda audio, _v=verdict: _v)
        voice._maybe_owner_interrupting(frames, np)
        assert voice._owner_barge is False, verdict


@pytest.mark.parametrize("said", ["幫我查中正路的實價登錄", "這份文件審核通過了嗎", "幫我打開 YouTube"])
def test_words_said_in_traditional_are_kept_as_said(said):
    """The vocabulary table turned 登錄 into 登入, 通過 into 透過 and 打開 into 開啟."""
    assert V._to_traditional(said) == said


def test_simplified_from_the_local_recogniser_is_still_converted():
    out = V._to_traditional("帮我查一下明天的天气")
    assert "帮" not in out and "气" not in out and out.startswith("幫我查")


def test_the_look_over_a_reply_is_early_and_often():
    assert V.NativeVoice.BARGE_CHECK_S <= 0.4 and V.NativeVoice.BARGE_CHECK_EVERY_S <= 0.25
