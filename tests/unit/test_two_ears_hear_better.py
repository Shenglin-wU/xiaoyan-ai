"""What the voice hears is right more often (owner, 2026-11-11: 「我希望能優化他讀取語音
正確性」).

The installed log showed which sentences came back wrong: short, quiet commands -
「待機」 as 「帶機」「再機」「開機」, 「告訴他你能做到什麼」 as 「告訴你們做到什麼」.
Measured on synthetic speech at the owner's microphone levels (peak 0.03-0.05 over a
room's noise floor; 121 short sentences, 39 long, 24 clips with nobody speaking):

  as it was                     short 79 %   (Gemini alone; the backup ear, when asked,
                                              wrote words for 17 of 24 no-speech clips)
  louder + the command words    short 89 %   no-speech 24 of 24 「none」
  both ears, one answer         short 97.5 % long 90 %   no-speech 0 of 24 with words

Synthetic speech is a regression set, not a microphone.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.orb import cloud_stt


# ---- a quiet capture is made loud enough --------------------------------------------------


def test_a_quiet_capture_is_brought_to_a_speaking_level():
    rng = np.random.default_rng(1)
    quiet = (rng.standard_normal(16000) * 0.01).astype(np.float32)
    quiet = quiet / np.abs(quiet).max() * 0.04 + 0.002          # peak 0.04, with a DC offset
    out = cloud_stt.loud_enough(quiet)
    assert abs(float(np.abs(out).max()) - cloud_stt.SPEECH_PEAK) < 0.02
    assert abs(float(out.mean())) < 1e-3                          # the offset went too


def test_speech_already_loud_and_encoded_audio_are_left_alone():
    loud = (np.sin(np.linspace(0, 200, 16000)) * 0.6).astype(np.float32)
    assert float(np.abs(cloud_stt.loud_enough(loud)).max()) == pytest.approx(0.6, abs=0.01)
    wav = b"RIFF....WAVE"
    assert cloud_stt.loud_enough(wav) is wav
    assert cloud_stt.loud_enough(np.zeros(0, dtype=np.float32)).size == 0


def test_near_silence_is_not_blown_up_without_limit():
    hiss = (np.random.default_rng(2).standard_normal(8000) * 0.0005).astype(np.float32)
    out = cloud_stt.loud_enough(hiss)
    assert float(np.abs(out).max()) <= float(np.abs(hiss - hiss.mean()).max()) * cloud_stt.MAX_GAIN + 1e-6


# ---- the words to spell with -----------------------------------------------------------------


def test_the_prompt_names_the_short_commands_and_still_asks_first_whether_anyone_spoke():
    prompt = cloud_stt._prompt("小言")
    for word in ("待機", "暫停", "換一首", "先不要發"):
        assert word in prompt
    assert "none" in prompt and prompt.index("none") < prompt.index("待機")
    assert "沒聽到就不要寫" in prompt


def test_everyday_posting_names_are_in_the_word_hint():
    from app.voice import voice_lexicon

    hint = voice_lexicon.stt_entity_prompt_snippet()
    for word in ("粉專", "FB", "脆", "Threads"):
        assert word in hint


# ---- the backup ear says nothing it was not sure of -------------------------------------------


@pytest.mark.parametrize("text,confidence,dropped", [
    ("換一首歌。", -0.46, "unsure"),                               # what it wrote over room noise
    ("請問你想查詢哪個地區的房價資訊呢?", -0.59, "unsure"),
    ("換一首歌", -0.01, ""),                                       # the same words, really said
    ("是待機", -0.008, ""),
    ("台灣繁體中文。", -0.009, "read_from_its_own_hint"),            # its hint's opening, read out
    ("請問有什麼可以幫忙的嗎", -0.02, "known_noise_answer"),
    ("", -3.0, ""),
])
def test_words_it_was_not_sure_of_are_not_words_anyone_said(text, confidence, dropped):
    hint = "台灣繁體中文。常見指令：換一首歌、音量調整成、待機、打開、查一下。可能出現的專有名詞與地名：Threads、脆、YouTube。"
    assert cloud_stt._not_heard(text, hint, confidence) == dropped


def test_a_long_run_of_the_hint_is_read_out_not_heard():
    hint = "台灣繁體中文。常見指令：換一首歌、音量調整成、待機、打開、查一下。可能出現的專有名詞與地名：Threads、脆、YouTube。"
    assert cloud_stt._not_heard("可能出現的專有名詞與地名：Threads、脆、YouTube", hint, -0.01) == "read_from_its_own_hint"


def test_how_sure_it_was_is_read_from_its_answer():
    assert cloud_stt._mean_logprob([{"logprob": -0.1}, {"logprob": -0.3}]) == pytest.approx(-0.2)
    assert cloud_stt._mean_logprob([]) is None and cloud_stt._mean_logprob(None) is None
    assert cloud_stt._mean_logprob([{"token": "x"}]) is None


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def test_the_backup_ear_asks_for_its_confidence_and_falls_back_when_refused(monkeypatch):
    sent = []

    class Client:
        def post(self, url, headers=None, files=None, data=None, timeout=None):
            sent.append(dict(data))
            if "include[]" in data:
                return _Resp(400, {"error": {"message": "include is not supported"}})
            return _Resp(200, {"text": "打開LINE"})

    monkeypatch.setattr(cloud_stt.keystore, "get_api_key", lambda name: "k")
    monkeypatch.setattr(cloud_stt, "_http_client", lambda: Client())
    out = cloud_stt._openai_transcribe(b"RIFF", wake_name="小言", timeout_s=3)
    assert out["ok"] and out["text"] == "打開LINE" and out["confidence"] is None
    assert "include[]" in sent[0] and "include[]" not in sent[1]


def test_noise_answered_with_words_comes_back_empty(monkeypatch):
    class Client:
        def post(self, url, headers=None, files=None, data=None, timeout=None):
            return _Resp(200, {"text": "換一首歌。", "logprobs": [{"logprob": -0.4}, {"logprob": -0.6}]})

    monkeypatch.setattr(cloud_stt.keystore, "get_api_key", lambda name: "k")
    monkeypatch.setattr(cloud_stt, "_http_client", lambda: Client())
    out = cloud_stt._openai_transcribe(b"RIFF", wake_name="小言", timeout_s=3)
    assert out["ok"] and out["text"] == "" and out["dropped"] == "unsure"


# ---- one answer from two ears -----------------------------------------------------------------


def _g(text, ok=True, **more):
    return {"ok": ok, "text": text, "reason": "ok" if ok else "ReadTimeout", "source": "generateContent", **more}


def _o(text, confidence, ok=True):
    return {"ok": ok, "text": text, "reason": "ok", "source": "openai:x", "confidence": confidence}


@pytest.mark.parametrize("first,second,text,why", [
    (_g("是待機"), _o("是待機。", -0.01), "是待機", "agree"),
    (_g("世代機"), _o("是待機", -0.008), "是待機", "other_preferred"),             # the other ear is sure
    (_g("先不要發"), _o("先不要吧。", -0.146), "先不要發", "gemini_preferred"),      # it is not
    (_g(""), _o("", -0.5), "", "gemini_none"),                                     # nobody spoke
    (_g(""), _o("換一首歌", -0.2), "", "gemini_none"),                              # Gemini's call
    (_g(""), _o("停", -0.01), "停", "other_sure_over_none"),                        # unless it is very sure
    (_g("", ok=False), _o("打開LINE", -0.02), "打開LINE", "other_only"),            # Gemini could not answer
    (_g("", ok=False), _o("", -0.6), "", "gemini_failed"),
    (_g("打開 YouTube"), {"ok": False, "text": "", "reason": "other_ear_not_back"}, "打開 YouTube", "gemini_only"),
])
def test_which_words_are_taken(first, second, text, why):
    out = cloud_stt._two_ears(first, second)
    assert out["text"] == text and out["chosen"] == why
    assert set(out["ears"]) == {"gemini", "other", "other_confidence"}


@pytest.fixture()
def both_keys(monkeypatch):
    asked = {"gemini": 0, "other": 0}
    monkeypatch.setattr(cloud_stt, "enabled", lambda: True)
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: True)

    def gemini(audio, **kw):
        asked["gemini"] += 1
        return _g("世代機")

    def other(wav, **kw):
        asked["other"] += 1
        return _o("是待機", -0.01)

    monkeypatch.setattr(cloud_stt, "_gemini_first", gemini)
    monkeypatch.setattr(cloud_stt, "_openai_transcribe", other)
    return asked


AUDIO = np.zeros(8000, dtype=np.float32)


def test_with_both_keys_both_ears_hear_the_sentence(both_keys):
    out = cloud_stt.transcribe(AUDIO, sample_rate=16000)
    assert out["text"] == "是待機" and both_keys["other"] == 1
    assert out["chosen"] in ("other_preferred", "other_sure_first")     # whichever was back first


def _ears_in_order(monkeypatch, *, gemini, other):
    """Both keys; Gemini answers only once `release` is set, the other ear at once."""
    import threading

    release = threading.Event()
    monkeypatch.setattr(cloud_stt, "enabled", lambda: True)
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: True)
    monkeypatch.setattr(cloud_stt, "_other_ear_resting", lambda: False)

    def slow_gemini(audio, **kw):
        release.wait(5)
        return gemini

    monkeypatch.setattr(cloud_stt, "_gemini_first", slow_gemini)
    monkeypatch.setattr(cloud_stt, "_openai_transcribe", lambda wav, **kw: other)
    return release


def test_the_ear_that_is_back_first_and_sure_is_not_kept_waiting(monkeypatch):
    """Installed records, 2026-11-12: words arrive 2.0 s after the sentence ends, and that
    is Gemini's time - the other ear had its answer about a second earlier, and when it is
    sure its words are the answer whatever Gemini says."""
    import time

    release = _ears_in_order(monkeypatch, gemini=_g("世代機"), other=_o("是待機", -0.01))
    started = time.time()
    try:
        out = cloud_stt.transcribe(AUDIO, sample_rate=16000)
    finally:
        release.set()
    assert out["text"] == "是待機" and out["chosen"] == "other_sure_first"
    assert time.time() - started < 2.0                              # Gemini was still thinking
    assert out["ears"] == {"gemini": None, "other": "是待機", "other_confidence": -0.01}
    assert "confidence" not in out                                  # a log-probability is not a 0..1 score


@pytest.mark.parametrize("other,why", [
    (_o("換一首歌", -0.2), "not sure of its words"),
    (_o("Open YouTube", -0.01), "English: what Gemini hears as English stays Gemini's"),
    (_o("", -0.01), "it heard nothing"),
    ({"ok": True, "text": "是待機", "reason": "ok", "source": "openai:x"}, "it came without its confidence"),
])
def test_an_answer_that_is_not_sure_by_itself_waits_for_gemini(monkeypatch, other, why):
    import threading

    release = _ears_in_order(monkeypatch, gemini=_g("打開 YouTube", language="en"), other=other)
    threading.Timer(0.2, release.set).start()

    out = cloud_stt.transcribe(AUDIO, sample_rate=16000)

    assert out["chosen"] != "other_sure_first", why
    assert out["text"] == "打開 YouTube"


def test_an_early_request_still_asks_gemini_alone(both_keys):
    out = cloud_stt.transcribe(AUDIO, sample_rate=16000, early=True)
    assert out["text"] == "世代機" and both_keys == {"gemini": 1, "other": 0}


def test_the_closed_sentence_asks_only_the_other_ear_when_gemini_already_answered(both_keys):
    """The early request's answer is Gemini's: asked again, the same audio was paid for twice."""
    out = cloud_stt.transcribe(AUDIO, sample_rate=16000, gemini_answer=lambda: _g("世代機"))
    assert out["text"] == "是待機" and both_keys == {"gemini": 0, "other": 1}
    # Gemini's early answer was 「nobody spoke」: that is an answer too, not a failure.
    none = cloud_stt.transcribe(AUDIO, sample_rate=16000, gemini_answer=_g(""))
    assert none["text"] == "是待機" and none["chosen"] in ("other_sure_over_none", "other_sure_first")
    assert both_keys["gemini"] == 0


def test_an_early_answer_that_never_came_leaves_the_other_ear(both_keys):
    def never():
        raise TimeoutError("the early request did not come back")

    out = cloud_stt.transcribe(AUDIO, sample_rate=16000, gemini_answer=never)
    assert out["text"] == "是待機" and out["chosen"] in ("other_only", "other_sure_first")


def test_with_one_key_nothing_changes(monkeypatch, both_keys):
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: False)
    out = cloud_stt.transcribe(AUDIO, sample_rate=16000)
    assert out["text"] == "世代機" and both_keys == {"gemini": 1, "other": 0}
    kept = cloud_stt.transcribe(AUDIO, sample_rate=16000, gemini_answer=_g("世代機"))
    assert kept["text"] == "世代機" and both_keys["other"] == 0


# ---- the orb: the early request asked Gemini alone, the closed sentence asks the other ear ----


def _voice(tmp_path):
    from app.orb import voice_native as V

    voice = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None,
                          require_wake=lambda: False)
    voice._log = lambda msg: None
    return voice


def _early(result, samples=32000):
    from concurrent import futures

    from app.orb import voice_native as V

    spec = V._Speculation(samples)
    spec.asks_cloud = True
    spec.decided.set()
    spec.future = futures.Future()
    spec.future.set_result(result)
    return spec


def test_the_closed_sentence_brings_in_the_other_ear_beside_the_early_answer(tmp_path, monkeypatch):
    from app.orb import voice_native as V

    asked = []

    class Provider:
        name = "gemini_cloud_stt"

        def available(self):
            return True

        def transcribe(self, audio, **kw):
            asked.append(sorted(k for k in kw if k in ("early", "gemini_answer")))
            first = kw["gemini_answer"]()                    # Gemini's own early answer
            assert first == {"ok": True, "text": "世代機", "reason": "ok", "language": "zh-TW", "model": "m"}
            return {"ok": True, "text": "是待機", "reason": "ok", "source": self.name, "chosen": "other_preferred",
                    "candidates": [{"text": "是待機", "language": "zh-TW", "confidence": 0.85}]}

    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: Provider())
    monkeypatch.setattr(cloud_stt, "other_ear_available", lambda: True)
    voice = _voice(tmp_path)
    monkeypatch.setattr(voice, "_stt_candidate_ready", lambda result, peak: True)
    monkeypatch.setattr(voice, "_choose_stt_result", lambda results, peak: results[0])
    early = {"ok": True, "text": "世代機", "avg_lp": -0.25, "no_sp": 0.05, "confidence": 0.85,
             "source": "dedicated:gemini_cloud_stt", "reason": "ok", "latency_s": 1.0, "candidates": [],
             "gemini_answer": {"ok": True, "text": "世代機", "reason": "ok", "language": "zh-TW", "model": "m"}}
    audio = np.zeros(32000 + int(0.25 * V.SR), dtype=np.float32)
    out = voice._run_stt_race(audio, 0.08, early=_early(early))
    assert out["text"] == "是待機" and out.get("chosen") == "other_preferred"
    assert asked == [["gemini_answer"]], "only the other ear is asked: Gemini has answered already"


def test_without_a_second_ear_the_early_answer_stands_as_before(tmp_path, monkeypatch):
    from app.orb import voice_native as V

    monkeypatch.setattr(cloud_stt, "other_ear_available", lambda: False)
    voice = _voice(tmp_path)
    submitted = []
    monkeypatch.setattr(voice, "_submit_stt", lambda kind, fn, audio: submitted.append(kind))
    monkeypatch.setattr(voice, "_stt_candidate_ready", lambda result, peak: True)
    monkeypatch.setattr(voice, "_choose_stt_result", lambda results, peak: results[0])
    early = {"ok": True, "text": "幫我打開YouTube", "avg_lp": -0.25, "no_sp": 0.05, "confidence": 0.9,
             "source": "dedicated:gemini_cloud_stt", "reason": "ok", "latency_s": 1.2, "candidates": []}
    out = voice._run_stt_race(np.zeros(32000 + int(0.25 * V.SR), dtype=np.float32), 0.08, early=_early(early))
    assert out["text"] == "幫我打開YouTube" and "dedicated" not in submitted


def test_an_early_answer_that_failed_is_told_as_a_failure_not_as_silence(tmp_path):
    voice = _voice(tmp_path)
    from concurrent import futures

    broken = futures.Future()
    broken.set_exception(RuntimeError("the early request died"))
    assert voice._early_answer(broken)["ok"] is False
    said_nothing = futures.Future()
    said_nothing.set_result({"ok": False, "text": "", "gemini_answer": {"ok": True, "text": "", "reason": "ok"}})
    assert voice._early_answer(said_nothing) == {"ok": True, "text": "", "reason": "ok"}   # 「nobody spoke」
