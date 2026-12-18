"""「我剛剛叫他待機 他還是會收音」

Installed log, 2026-11-14 (0.1.96): 待機 at 18:01:52. At 18:04:10, while the owner talked
to a colleague, 0.39 s of that talk came back from the recogniser on this computer as
the name alone - it is handed the name as a hot word and writes it back by itself. The
rest ended with 「我在，請說」 and the next three sentences (「開價多少？開價多少」…) were
answered. A name heard only by that recogniser is now heard once more by the cloud
before the rest ends.
"""
from __future__ import annotations

import pytest

from app.orb import voice_native as V


@pytest.fixture
def voice(tmp_path, monkeypatch):
    v = V.NativeVoice(str(tmp_path / "models"), "", lambda *a: None, lambda: "FRIDAY", lambda s: None)
    v.logged = []
    v._log = v.logged.append
    v._standby = True
    v.asked = []
    v.cloud = {"ok": True, "text": "FRIDAY", "source": "dedicated:gemini_cloud_stt", "candidates": []}

    def cloud(audio, *a, **k):
        v.asked.append(audio)
        if isinstance(v.cloud, Exception):
            raise v.cloud
        return dict(v.cloud)

    monkeypatch.setattr(v, "_dedicated_transcribe_result", cloud)
    return v


def _local(text):
    return {"ok": True, "text": text, "source": "local", "avg_lp": -0.4, "no_sp": 0.1}


def test_a_name_the_cloud_hears_too_ends_the_rest(voice):
    out = voice._name_confirmed_while_resting(b"clip", _local("Friday"))
    assert out is not None and out["source"].startswith("dedicated")
    assert voice.asked == [b"clip"]
    assert any("confirmed" in line and "not confirmed" not in line for line in voice.logged)


def test_the_whole_sentence_the_cloud_heard_is_what_goes_on(voice):
    voice.cloud = {"ok": True, "text": "FRIDAY，幫我播放音樂", "source": "dedicated:gemini_cloud_stt"}
    out = voice._name_confirmed_while_resting(b"clip", _local("Friday"))
    assert out["text"] == "FRIDAY，幫我播放音樂"


def test_talk_the_local_recogniser_turned_into_the_name_stays_resting(voice):
    voice.cloud = {"ok": True, "text": "開價多少", "source": "dedicated:gemini_cloud_stt"}
    assert voice._name_confirmed_while_resting(b"clip", _local("Friday")) is None
    assert any("not confirmed" in line and "still resting" in line for line in voice.logged)
    assert not any("開價" in line for line in voice.logged)        # never the words in the log


def test_a_sound_the_cloud_calls_nobody_speaking_stays_resting(voice):
    voice.cloud = {"ok": False, "text": "", "source": "dedicated", "reason": "empty",
                   "gemini_answer": {"ok": True, "text": ""}}
    assert voice._name_confirmed_while_resting(b"clip", _local("FRIDAY")) is None


@pytest.mark.parametrize("cloud", [
    {"ok": False, "text": "", "source": "dedicated", "reason": "no_key",
     "gemini_answer": {"ok": False, "text": ""}},
    {"ok": False, "text": "", "source": "dedicated", "reason": "timeout"},
    RuntimeError("no provider"),
])
def test_a_name_nobody_could_confirm_keeps_xiaoyan_resting(voice, cloud):
    """Owner, 2026-11-20: 「待機就是無論如何都不能回復 除非主人叫他」. A name the check timed
    out on woke 小言 at 19:15 and 20:31 and the talk that followed was answered. Asked
    twice; still unconfirmed, it stays resting (the ball and typing always wake it)."""
    voice.cloud = cloud
    statuses = []
    voice.on_status = statuses.append
    assert voice._name_confirmed_while_resting(b"clip", _local("Friday")) is None
    assert len(voice.asked) == 2
    assert any("nobody could confirm" in line and "still resting" in line for line in voice.logged)
    assert statuses and "點小言球" in statuses[-1]


def test_a_name_confirmed_on_the_second_try_wakes(voice, monkeypatch):
    answers = [RuntimeError("timeout"),
               {"ok": True, "text": "FRIDAY", "source": "dedicated:gemini_cloud_stt", "candidates": []}]

    def cloud(audio, *a, **k):
        voice.asked.append(audio)
        a0 = answers.pop(0)
        if isinstance(a0, Exception):
            raise a0
        return a0

    monkeypatch.setattr(voice, "_dedicated_transcribe_result", cloud)
    out = voice._name_confirmed_while_resting(b"clip", _local("Friday"))
    assert out is not None and out["source"].startswith("dedicated") and len(voice.asked) == 2


def test_what_holds_no_name_is_not_sent_anywhere(voice):
    local = _local("開價多少")
    assert voice._name_confirmed_while_resting(b"clip", local) is local   # dropped by the resting rule
    assert voice.asked == []


def test_a_failed_local_hearing_is_not_sent_either(voice):
    heard = {"ok": False, "text": "", "source": "local", "reason": "standby_no_local_stt"}
    assert voice._name_confirmed_while_resting(b"clip", heard) is heard
    assert voice.asked == []


def test_the_handler_stays_resting_and_silent(voice, monkeypatch):
    """Through _handle: nothing is dispatched, nothing is said, the rest goes on."""
    sent, said, status = [], [], []
    voice.on_text = lambda *a: sent.append(a)
    voice.on_status = status.append
    monkeypatch.setattr(V, "_speak_status_with_latency", lambda *a, **k: said.append(a) or True)
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": True, "score": 0.525})
    monkeypatch.setattr(voice, "_take_enrollment_clip", lambda audio: False)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _local("Friday"))
    voice._model = object()
    voice.cloud = {"ok": True, "text": "開價多少", "source": "dedicated:gemini_cloud_stt"}
    voice._handle(b"clip", 0.39, 0.0283)
    assert voice._standby is True
    assert sent == [] and said == []
    assert status and status[-1] == voice._standby_status()


def test_the_handler_wakes_when_the_name_was_really_called(voice, monkeypatch):
    said = []
    monkeypatch.setattr(V, "_speak_status_with_latency", lambda *a, **k: said.append(a) or True)
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": True, "score": 0.6})
    monkeypatch.setattr(voice, "_take_enrollment_clip", lambda audio: False)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _local("Friday"))
    voice._model = object()
    voice._handle(b"clip", 0.4, 0.07)
    assert voice._standby is False and said               # 「我在，請說」


def test_xiaoyan_says_nothing_of_its_own_while_resting(tmp_path, monkeypatch):
    """Reports, finished jobs, security alerts and watchers spoke through the server with
    only the voice switch asked - never whether the owner had put 小言 to rest."""
    from app import paths
    from app.voice import runtime as voice_runtime

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(voice_runtime, "settings", lambda: {"voice_reply": True})
    assert voice_runtime.server_may_speak()
    (tmp_path / "voice").mkdir()
    (tmp_path / "voice" / "resting.json").write_text('{"resting": true}', encoding="utf-8")
    assert voice_runtime.owner_put_xiaoyan_to_rest() and not voice_runtime.server_may_speak()


def test_the_orb_and_the_server_read_the_same_resting_file(tmp_path):
    from app import paths
    from app.voice import runtime as voice_runtime

    v = V.NativeVoice(str(tmp_path / "models"), "", lambda *a: None, lambda: "FRIDAY", lambda s: None)
    v._log_path = str(paths.DATA_ROOT / "orb_voice.log")
    v._set_resting(True)
    try:
        assert voice_runtime.owner_put_xiaoyan_to_rest()
    finally:
        v._set_resting(False)
    assert not voice_runtime.owner_put_xiaoyan_to_rest()
