"""Voiceprint: only the owner's voice is a command, once they enrolled."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.orb import voice_native as V
from app.voice import voiceprint as vp


@pytest.fixture
def fake_embed(monkeypatch):
    """A 'voice' is the value of the first sample; its embedding points that way."""
    def embed(audio, sample_rate=16000):
        v = np.zeros(192, dtype=np.float32)
        v[int(round(float(np.asarray(audio)[0]) * 10)) % 192] = 1.0
        return v
    monkeypatch.setattr(vp, "embed", embed)
    monkeypatch.setattr(vp, "engine_available", lambda: True)
    monkeypatch.setattr(vp, "model_path", lambda: "model.onnx")
    yield
    vp.forget()


def _clip(voice, seconds=2.0):
    return np.full(int(16000 * seconds), voice, dtype=np.float32)


def test_nothing_is_checked_before_enrolment(fake_embed):
    vp.forget()
    assert vp.active() is False
    assert vp.check(_clip(0.3))["owner"] is None


def test_the_owner_passes_and_another_voice_does_not(fake_embed):
    profile = vp.enroll([_clip(0.3), _clip(0.3), _clip(0.3)])
    assert profile["clips"] == 3 and vp.active()
    assert vp.check(_clip(0.3))["owner"] is True
    assert vp.check(_clip(0.7))["owner"] is False


def test_too_little_speech_is_not_a_profile(fake_embed):
    with pytest.raises(ValueError):
        vp.enroll([_clip(0.3, 0.5), _clip(0.3, 0.5), _clip(0.3, 3.0)])


def test_it_can_be_forgotten(fake_embed):
    """There is no on/off any more - 「聲紋辨識是常駐功能 不用關閉」 - but an older
    profile that was switched off is still honoured until it is re-recorded."""
    vp.enroll([_clip(0.3), _clip(0.3)])
    assert vp.forget() is True and vp.load_profile() is None


def test_the_profile_holds_numbers_not_audio(fake_embed):
    import json

    vp.enroll([_clip(0.3), _clip(0.3)])
    raw = json.loads(vp._profile_file().read_text(encoding="utf-8"))
    assert set(raw) == {"embedding", "clips", "self_agreement", "threshold", "enabled", "created_at"}
    assert len(raw["embedding"]) == 192


def test_enrolment_clips_are_samples_not_commands(fake_embed, tmp_path):
    sent, progress, done = [], [], []
    voice = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "FRIDAY", lambda s: None)
    voice.start_enrollment(2, lambda n, need: progress.append(n), done.append)
    voice._handle(_clip(0.3), 2.0, 0.08)
    voice._handle(_clip(0.3), 2.0, 0.08)
    assert progress == [1, 2] and done and done[0]["ok"] and sent == []


def test_a_stranger_is_ignored_and_a_broken_check_never_drops(fake_embed, tmp_path, monkeypatch):
    vp.enroll([_clip(0.3), _clip(0.3)])
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    assert voice._not_the_owner(_clip(0.7)).startswith("not_owner_voice")
    assert voice._not_the_owner(_clip(0.3)) == ""
    monkeypatch.setattr(vp, "check", lambda *a, **k: 1 / 0)
    assert voice._not_the_owner(_clip(0.7)) == ""


@pytest.mark.skipif(vp.model_path() is None or not vp.engine_available(),
                    reason="voiceprint model not downloaded on this machine")
def test_the_real_model_embeds_speech_like_audio():
    monkey = np.sin(np.linspace(0, 2000, 32000)).astype(np.float32) * 0.1
    vec = vp.__dict__["embed"](monkey)
    assert vec.shape == (192,) and abs(float(np.linalg.norm(vec)) - 1.0) < 1e-3


def _stt(text):
    return {"ok": True, "text": text, "source": "dedicated:gemini_cloud_stt",
            "avg_lp": -0.2, "no_sp": 0.05}


def _voice(tmp_path, monkeypatch, sent):
    voice = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "FRIDAY", lambda s: None,
                          require_wake=lambda: True)
    monkeypatch.setattr(voice, "_dispatch_text",
                        lambda text, source, utterance_id="": sent.append(text))
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    return voice


def test_the_owners_voice_needs_no_name(fake_embed, tmp_path, monkeypatch):
    """「如果有聲紋 是否就不用每一句話叫他名字?」"""
    vp.enroll([_clip(0.3), _clip(0.3)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("今天天氣怎麼樣"))
    voice._handle(_clip(0.3), 2.0, 0.08)
    assert sent == ["今天天氣怎麼樣"]


def test_someone_else_still_needs_to_be_the_owner(fake_embed, tmp_path, monkeypatch):
    vp.enroll([_clip(0.3), _clip(0.3)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("FRIDAY今天天氣怎麼樣"))
    voice._handle(_clip(0.7), 2.0, 0.08)
    assert sent == []


def test_without_a_voiceprint_the_name_is_still_needed(fake_embed, tmp_path, monkeypatch):
    vp.forget()
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("今天天氣怎麼樣"))
    voice._handle(_clip(0.3), 2.0, 0.08)
    assert sent == []


@pytest.fixture
def cosine_embed(monkeypatch):
    """A clip's first sample is its cosine to the owner's direction."""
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


def test_across_the_room_the_owner_is_unsure_not_a_stranger(cosine_embed):
    """Across the room the owner scored 0.15-0.40 and every sentence was dropped."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    assert vp.check(_clip(0.9))["owner"] is True
    unsure = vp.check(_clip(0.3))
    assert unsure["owner"] is None and unsure["reason"] == "unsure"
    assert vp.check(_clip(0.05))["owner"] is False


def test_an_unsure_sentence_is_not_dropped_but_needs_the_name(cosine_embed, tmp_path, monkeypatch):
    """A voice that still resembles the owner (the owner across the room) is heard
    when it says the name."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("今天天氣怎麼樣"))
    voice._handle(_clip(0.4), 2.0, 0.03)
    assert sent == []
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("FRIDAY今天天氣怎麼樣"))
    voice._handle(_clip(0.4), 2.0, 0.03)
    assert sent and "今天天氣怎麼樣" in sent[-1]


def test_a_voice_that_is_not_the_owners_is_not_let_in_by_the_name(cosine_embed, tmp_path,
                                                                  monkeypatch):
    """「那天我沒來公司…我希望他是辨識到我的聲音 才送出指令」: the room measured 0.20-0.24
    while the owner measures 0.45-0.60. Saying the name is not a way past that."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("FRIDAY今天天氣怎麼樣"))
    voice._handle(_clip(0.24), 2.0, 0.05)
    assert sent == []


def test_a_command_the_owner_really_gave_teaches_the_far_voice(cosine_embed, tmp_path,
                                                               monkeypatch):
    """A real command from across the room widens the profile; a name-only fragment
    or a quiet scrap does not (those walked it away from the recorded voice)."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    before = vp.check(_clip(0.4))["score"]
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio",
                        lambda *a, **k: _stt("FRIDAY幫我把音量調到三十"))
    voice._handle(_clip(0.4), 2.0, 0.09)
    profile = vp.load_profile()
    assert sent and profile["learned"] and profile["enrolled"]
    assert vp.check(_clip(0.4))["score"] > before
    assert vp.check(_clip(1.0))["owner"] is True, "the enrolled voice still passes"
    assert vp.resemblance() >= vp.MIN_RESEMBLANCE


def test_a_weak_match_teaches_nothing(cosine_embed, tmp_path, monkeypatch):
    vp.enroll([_clip(1.0), _clip(1.0)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("FRIDAY幾點了"))
    voice._handle(_clip(0.18), 2.0, 0.03)
    assert "learned" not in vp.load_profile()


def test_a_stranger_is_never_sent_to_speech_recognition(fake_embed, tmp_path, monkeypatch):
    """A song's lyrics were each transcribed by Gemini and then dropped."""
    vp.enroll([_clip(0.3), _clip(0.3)])
    sent, transcribed = [], []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio",
                        lambda *a, **k: transcribed.append(1) or _stt("啦啦啦"))
    voice._handle(_clip(0.7), 2.0, 0.08)
    assert transcribed == [] and sent == []


def test_an_unsure_voice_cannot_say_26_characters_a_second(cosine_embed, tmp_path, monkeypatch):
    """0.87 s of voice came back as 「FRIDAY幫我查一下新竹市中正路的實價登錄」."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio",
                        lambda *a, **k: _stt("FRIDAY幫我查一下新竹市中正路的實價登錄"))
    voice._handle(_clip(0.4), 0.87, 0.09)
    assert sent == []
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("FRIDAY幾點了"))
    voice._handle(_clip(0.4), 1.5, 0.09)
    assert sent, "a normal pace from the same voice still goes through"


def test_the_owner_keeps_talking_without_the_name(cosine_embed, tmp_path, monkeypatch):
    """「幫我打開 YouTube」 went through; 「播放音樂」 two seconds later scored 0.42 and
    was dropped for not saying the name again."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("今天天氣怎麼樣"))
    voice._handle(_clip(0.9), 2.0, 0.1)                 # sure it is the owner
    assert sent == ["今天天氣怎麼樣"]
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("那明天呢"))
    voice._handle(_clip(0.42), 1.2, 0.1)                # unsure, same turn
    assert sent[-1] == "那明天呢"


def test_an_unsure_voice_out_of_the_blue_still_needs_the_name(cosine_embed, tmp_path, monkeypatch):
    vp.enroll([_clip(1.0), _clip(1.0)])
    sent = []
    voice = _voice(tmp_path, monkeypatch, sent)
    voice._owner_until = 0.0
    monkeypatch.setattr(voice, "_transcribe_audio", lambda *a, **k: _stt("那明天呢"))
    voice._handle(_clip(0.42), 1.2, 0.1)
    assert sent == []


def test_the_owners_voice_over_a_reply_stops_it(cosine_embed, tmp_path, monkeypatch):
    """「我發現我在講話 他不會停下來聽我講」: a loud reply put the bar above the owner's
    own voice, so nothing counted as an interruption. The voiceprint decides."""
    import numpy as np

    vp.enroll([_clip(1.0), _clip(1.0)])
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    started = []
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=lambda: (started.append(1), target())))
    frames = [np.full(int(16000 * V.BLOCK_S), 0.95, dtype=np.float32) for _ in range(40)]
    voice._maybe_owner_interrupting(frames, np)
    assert voice._owner_barge is True and started

    voice._owner_barge = False
    voice._barge_checked_at = 0.0
    stranger = [np.full(int(16000 * V.BLOCK_S), 0.05, dtype=np.float32) for _ in range(40)]
    voice._maybe_owner_interrupting(stranger, np)
    assert voice._owner_barge is False, "its own echo or the room does not interrupt it"


def test_a_short_burst_is_not_enough_to_look(cosine_embed, tmp_path, monkeypatch):
    import numpy as np

    vp.enroll([_clip(1.0), _clip(1.0)])
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=target))
    voice._maybe_owner_interrupting([np.zeros(int(16000 * V.BLOCK_S), dtype=np.float32)], np)
    assert voice._owner_barge is False


def test_learning_may_widen_the_profile_but_not_walk_away(cosine_embed):
    """Measured on the owner's machine: 25 learned samples in one day pulled the
    profile to cosine 0.356 from the voice they recorded, and quiet noise then scored
    0.52 - 「桃園市」 and 「健保費」 arrived as commands during a volume change."""
    vp.enroll([_clip(1.0), _clip(1.0)])
    import numpy as np

    far = vp.embed(_clip(0.2))
    for _ in range(25):
        vp.learn(far)
    assert vp.resemblance() >= vp.MIN_RESEMBLANCE
    assert vp.check(_clip(1.0))["owner"] is True, "the recorded voice still passes"


def test_a_reset_puts_the_recorded_voiceprint_back(cosine_embed):
    vp.enroll([_clip(1.0), _clip(1.0)])
    vp.learn(vp.embed(_clip(0.6)))
    assert vp.resemblance() < 1.0
    assert vp.reset_learned() is True
    assert vp.resemblance() == 1.0 and "learned" not in vp.load_profile()


def test_a_quiet_scrap_is_not_the_owner_continuing(cosine_embed, tmp_path, monkeypatch):
    vp.enroll([_clip(1.0), _clip(1.0)])
    voice = _voice(tmp_path, monkeypatch, [])
    voice._owner_until = _now_plus(5)
    unsure = {"reason": "unsure", "score": 0.40, "vector": vp.embed(_clip(0.4))}
    assert voice._owner_is_still_talking(unsure, "桃園市", 0.017) is False
    assert voice._owner_is_still_talking(unsure, "幫我把音量調到三十", 0.017) is True
    assert voice._owner_is_still_talking(unsure, "下一首", 0.09) is True


def test_only_a_real_command_teaches(cosine_embed, tmp_path, monkeypatch):
    vp.enroll([_clip(1.0), _clip(1.0)])
    voice = _voice(tmp_path, monkeypatch, [])
    unsure = {"reason": "unsure", "score": 0.40, "vector": vp.embed(_clip(0.4))}
    voice._learn_owner_voice(unsure, "桃園市", 0.017)
    assert "learned" not in (vp.load_profile() or {})
    voice._learn_owner_voice(unsure, "幫我把音量調到三十", 0.09)
    assert len(vp.load_profile()["learned"]) == 1


def _now_plus(seconds):
    import time
    return time.time() + seconds


def test_a_line_cut_at_its_comma_waits_for_the_rest(fake_embed, tmp_path):
    """A new user (2026-11-02): the line was ticked after 「今天天氣怎麼樣，」 while they
    were still reading, and its second half became line two."""
    from app.orb import app as orb_app

    progress, done = [], []
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    lines = orb_app.Orb.VOICEPRINT_LINES[:2]
    need = [orb_app._speech_seconds_needed(line) for line in lines]
    full = [max(vp.MIN_CLIP_S, n) for n in need]           # what each line must reach
    voice.start_enrollment(2, lambda n, k: progress.append(n), done.append, need_seconds=need)
    voice._handle(_clip(0.3, seconds=full[0] * 0.6), 1.0, 0.08)    # 「今天天氣怎麼樣」
    assert progress == [] and not done
    voice._handle(_clip(0.3, seconds=full[0] * 0.6), 1.0, 0.08)    # 「出門要不要帶傘」
    assert progress == [1] and not done
    voice._handle(_clip(0.3, seconds=full[1] * 1.2), 1.0, 0.08)    # the second line, whole
    assert progress == [1, 2] and done and done[0]["ok"]
