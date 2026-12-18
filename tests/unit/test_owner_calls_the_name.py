"""2026-10-09, orb_voice.log: the owner called 「Friday」 four to six times within fifteen
seconds, the voiceprint said 0.50-0.66 (the owner) each time, and the recogniser on this
computer heard 「Fry Day」 at avg_lp -1.0 - every call was dropped as a weak bare name,
in silence. The voiceprint is the independent evidence the weak-name rule asks for."""

from __future__ import annotations

import time
from types import SimpleNamespace

from app.orb import voice_native as V
from app.voice import acceptance


def _bare(**kw):
    args = dict(wake_name="Friday", active_conversation=True, wake_matched=True,
                avg_logprob=-1.05, no_speech_prob=0.56, audio_duration_s=0.42, peak=0.027)
    args.update(kw)
    return acceptance.decide("", **args)


def test_the_owners_voice_calling_the_name_wakes():
    assert _bare(owner_voice=True).reason == "wakeword_only"
    assert _bare(owner_voice=True, peak=0.013).accepted          # the owner across the room


def test_without_the_voiceprint_a_weak_name_is_still_ignored():
    assert _bare().reason == "weak_wakeword_only"


def test_a_long_stretch_heard_as_only_the_name_is_not_a_call():
    assert _bare(owner_voice=True, audio_duration_s=6.8).reason == "weak_wakeword_only"


class _FakeModel:
    def __init__(self, text, avg_lp, no_sp):
        self.seg = SimpleNamespace(text=text, avg_logprob=avg_lp, no_speech_prob=no_sp)

    def transcribe(self, *args, **kwargs):
        return [self.seg], {}


def _orb(tmp_path, monkeypatch, text, owner):
    spoken, sent = [], []
    monkeypatch.setattr(V.voice_out, "speak", spoken.append)
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None)
    monkeypatch.setattr(nv, "_owner_verdict", lambda audio: owner)
    nv._model = _FakeModel(text, avg_lp=-1.05, no_sp=0.56)
    nv._handle(b"audio", 0.42, 0.027)
    return nv, spoken, sent


def test_orb_wakes_when_the_voiceprint_vouches_for_a_quiet_call(tmp_path, monkeypatch):
    nv, spoken, sent = _orb(tmp_path, monkeypatch, "Fri Day", {"owner": True, "score": 0.55})

    assert nv._awake_until > time.time()
    assert spoken == ["我在，請說。"] and sent == []


def test_a_loose_spelling_of_the_name_wakes_and_is_never_sent_as_a_command(tmp_path, monkeypatch):
    nv, spoken, sent = _orb(tmp_path, monkeypatch, "Fry Day", {"owner": True, "score": 0.55})

    assert sent == [] and spoken == ["我在，請說。"]


def test_the_same_quiet_call_without_the_voiceprint_stays_silent(tmp_path, monkeypatch):
    nv, spoken, sent = _orb(tmp_path, monkeypatch, "Fri Day", {"owner": None})

    assert nv._awake_until == 0.0 and spoken == [] and sent == []


def test_only_the_name_is_the_whole_utterance(tmp_path):
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    assert nv._only_the_name("Fry Day") and nv._only_the_name("嘿 Fryday")
    assert not nv._only_the_name("Fry Day open the light")
    zh = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "小言", lambda s: None)
    assert not zh._only_the_name("小燕")
