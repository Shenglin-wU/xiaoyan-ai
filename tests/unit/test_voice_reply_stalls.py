"""Voice stalls measured on the owner's machine (0.1.50, physical mic).

- each reply started a new PowerShell before any sound (~0.5 s per chunk, unmeasured);
- a 6.3 s pause of a busy machine was taken for Windows waking up, and the reply that
  had just started was stopped;
- pieces of one sentence waited in line for each other's transcription (up to 1.7 s).
"""

from __future__ import annotations

import queue
import time

import numpy as np

from app.orb import voice_native as V
from app.orb import voice_out


def test_replies_play_in_process_and_start_is_measured_after_play(monkeypatch):
    calls, started = [], []
    modes = iter(["playing", "playing", "stopped"])

    def fake_mci(command):
        calls.append(command.split()[0])
        if command.startswith("status") and command.endswith("length"):
            return 0, "900"
        if command.startswith("status"):
            return 0, next(modes)
        return 0, ""

    monkeypatch.setattr(voice_out, "_mci", fake_mci)
    monkeypatch.setattr(voice_out.sys, "platform", "win32")
    g = voice_out._gen["n"]
    voice_out._start_callbacks[g] = lambda: started.append(list(calls))
    assert voice_out._play_audio_file("C:/nowhere/reply.mp3", g) is True
    assert started and started[0] == ["open", "play"]          # started only once play accepted
    assert calls[-1] == "close"


def test_no_mci_falls_back_to_the_old_player(monkeypatch):
    monkeypatch.setattr(voice_out, "_mci", lambda command: (263, ""))  # MCIERR_INVALID_DEVICE_NAME
    assert voice_out._play_mci("C:/nowhere/reply.mp3", voice_out._gen["n"]) is None


def _nv(tmp_path):
    return V.NativeVoice(model_dir=str(tmp_path), ca_cert="", on_text=lambda *a: None,
                         get_name=lambda: "小言", on_status=lambda *a: None,
                         on_active=lambda *a: None)


def test_a_busy_pause_does_not_cut_off_the_reply(tmp_path, monkeypatch):
    stopped = []
    monkeypatch.setattr(V.voice_out, "stop", lambda **k: stopped.append(True))
    nv = _nv(tmp_path)
    assert nv._recover_capture_after_gap(6.3) is True     # transports still reset
    assert stopped == []                                   # the reply keeps playing
    assert nv._recover_capture_after_gap(600) is True      # a real sleep stops it
    assert stopped == [True]


def _piece(seconds, submitted, uid):
    return (np.full(int(V.SR * seconds), 0.1, dtype=np.float32), seconds, 0.1, submitted, 7, uid)


def test_waiting_pieces_of_one_sentence_are_transcribed_once(tmp_path, monkeypatch):
    nv = _nv(tmp_path)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": None})
    q = queue.Queue()
    q.put(_piece(0.8, 101.5, "b"))
    q.put(_piece(0.6, 103.0, "c"))
    q.put(_piece(0.5, 120.0, "later"))                    # a new sentence, much later
    joined, carry = nv._join_queued_fragments(_piece(1.0, 100.0, "a"), q)
    audio, dur, peak, submitted, live_token, uid = joined
    assert abs(V._audio_seconds(audio) - (2.4 + 2 * 0.25)) < 0.01
    assert (dur, submitted, live_token, uid) == (2.4, 103.0, 0, "a")
    assert carry[5] == "later" and q.empty()


def test_a_piece_that_is_not_the_owner_is_left_out(tmp_path, monkeypatch):
    nv = _nv(tmp_path)
    monkeypatch.setattr(nv, "_owner_verdict",
                        lambda audio: {"owner": False if len(audio) == int(V.SR * 0.6) else None})
    q = queue.Queue()
    q.put(_piece(0.6, 101.0, "tv"))
    q.put(_piece(0.8, 102.0, "b"))
    joined, carry = nv._join_queued_fragments(_piece(1.0, 100.0, "a"), q)
    assert abs(V._audio_seconds(joined[0]) - (1.8 + 0.25)) < 0.01 and carry is None


def test_nothing_waiting_or_enrolling_is_left_alone(tmp_path):
    nv = _nv(tmp_path)
    item = _piece(1.0, 100.0, "a")
    assert nv._join_queued_fragments(item, queue.Queue()) == (item, None)
    nv._enroll = {"clips": []}
    q = queue.Queue()
    q.put(_piece(0.8, 101.0, "b"))
    assert nv._join_queued_fragments(item, q) == (item, None) and not q.empty()


def test_a_held_back_piece_still_counts_as_talking(tmp_path):
    sent = []
    nv = V.NativeVoice(model_dir=str(tmp_path), ca_cert="", on_text=sent.append,
                       get_name=lambda: "小言", on_status=lambda *a: None,
                       on_active=lambda *a: None)
    nv._stt_q = queue.Queue()
    nv._speech_active = False
    nv._pending = ["查一下台北天氣"]
    nv._stt_carry = _piece(0.5, 1.0, "x")
    nv._pending_first_t = nv._pending_t = time.time() - 2.0    # quiet long enough to send
    nv._maybe_dispatch_pending()
    assert sent == [] and nv._pending == ["查一下台北天氣"]      # but a piece is still waiting
    nv._stt_carry = None
    nv._maybe_dispatch_pending()
    assert sent and "台北天氣" in str(sent[0])


def test_a_reply_opening_on_a_short_word_still_starts_speaking_early():
    """「好，我查到了，明天台北…」: the 2-character 「好，」 was too short to lead, so
    the whole 40-character sentence was synthesised (~1.8 s) before any sound."""
    from app.voice import speech_chunker

    chunks = speech_chunker.chunk("好，我查到了，明天台北白天多雲，午後有雷陣雨。另外晚上會降溫。")
    assert chunks[0] == "好，我查到了，"
    assert "".join(chunks) == "好，我查到了，明天台北白天多雲，午後有雷陣雨。另外晚上會降溫。"
    assert speech_chunker.chunk("價格是 1,234 元，比昨天高。")[0] == "價格是 1,234 元，"
