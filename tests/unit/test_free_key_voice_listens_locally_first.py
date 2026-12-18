"""Owner, 2026-11-05: 「我需要免費金鑰辨識語音也要快一點」. Outside a conversation, every
line from the TV or across the room went to the cloud recogniser and was then thrown
away as not the owner's voice; on a free key the owner's own next sentence waited behind
them for the minute's allowance. A voice the voiceprint cannot vouch for is first heard
on this computer, and only a heard name sends the sentence to the cloud."""

from __future__ import annotations

import numpy as np

from app.orb import voice_native as V


def _voice(tmp_path):
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", lambda t, uid="": sent.append(t), lambda: "小言",
                       lambda s: None, require_wake=lambda: True)
    return nv, sent


class _Cloud:
    def available(self):
        return True


def _run(tmp_path, monkeypatch, local_text, verdict, cloud_text="小言幫我播放工作音樂", sent_out=None):
    nv, sent = _voice(tmp_path)
    nv._model = object()                      # a recogniser on this computer
    asked = []
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: _Cloud())

    def confirm(audio, *a, **k):
        asked.append("cloud")
        return {"ok": True, "text": cloud_text, "source": "dedicated:test", "candidates": []}
    monkeypatch.setattr(nv, "_dedicated_transcribe_result", confirm)

    def transcribe(audio, peak, live_token=0, *, local_only=False):
        asked.append("local" if local_only else "cloud")
        text = local_text if local_only else "小言幫我播放工作音樂"
        return {"ok": True, "text": text, "source": "local" if local_only else "dedicated:test",
                "avg_lp": -0.2, "no_sp": 0.05}

    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: dict(verdict))
    monkeypatch.setattr(nv, "_transcribe_audio", transcribe)
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    nv._handle(np.full(32000, 0.05, dtype=np.float32), 2.0, 0.08)
    if sent_out is not None:
        sent_out.extend(sent)
    return asked


def test_a_voice_that_may_not_be_the_owner_is_heard_here_first(tmp_path, monkeypatch):
    asked = _run(tmp_path, monkeypatch, "今天的新聞報導", {"owner": None, "reason": "unsure", "score": 0.3})
    assert asked == ["local"], "nothing went to the cloud for a line with no name"


def test_the_name_heard_here_sends_the_sentence_to_the_cloud(tmp_path, monkeypatch):
    asked = _run(tmp_path, monkeypatch, "小言幫我播放工作音樂", {"owner": None, "reason": "unsure", "score": 0.4})
    assert asked == ["local", "cloud"]


def test_a_name_only_this_computer_heard_is_not_taken_on_its_own_word(tmp_path, monkeypatch):
    """Installed log 2026-11-27 09:15: after ten quiet minutes the local recogniser (told
    to expect the name) heard it, the cloud heard the same clip with no name - and the
    local guess used to confirm itself, so talk not meant for 小言 was answered."""
    sent = []
    asked = _run(tmp_path, monkeypatch, "小言我等一下過去", {"owner": True, "score": 0.46},
                 cloud_text="我等一下過去", sent_out=sent)
    assert asked[-1] == "cloud"
    assert sent == [], "a name the cloud did not hear sends nothing"


def test_the_owners_own_voice_goes_straight_to_the_cloud(tmp_path, monkeypatch):
    asked = _run(tmp_path, monkeypatch, "", {"owner": True, "score": 0.7})
    assert asked == ["cloud"]


# ── 「我沒有叫他設定鬧鐘 他自己跳」 (2026-11-05): a video said the name + a command ──────
def _named(tmp_path, monkeypatch, *, score, peak, media):
    nv, sent = _voice(tmp_path)
    nv._model = None
    nv.media_playing = lambda: media
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: {"owner": None, "reason": "unsure", "score": score})
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: {
        "ok": True, "text": "小言幫我設定鬧鐘", "source": "dedicated:test", "avg_lp": -0.2, "no_sp": 0.05})
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(nv, "_dispatch_text", lambda t, s, utterance_id="": sent.append(t))
    nv._handle(np.full(32000, peak, dtype=np.float32), 1.2, peak)
    return sent


def test_a_video_saying_the_name_is_not_a_command(tmp_path, monkeypatch):
    assert _named(tmp_path, monkeypatch, score=0.294, peak=0.0275, media=True) == []


def test_a_quiet_unsure_voice_saying_the_name_is_the_room(tmp_path, monkeypatch):
    assert _named(tmp_path, monkeypatch, score=0.294, peak=0.0275, media=False) == []


def test_the_owner_calling_the_name_close_to_the_mic_still_works(tmp_path, monkeypatch):
    assert _named(tmp_path, monkeypatch, score=0.33, peak=0.06, media=False) != []
