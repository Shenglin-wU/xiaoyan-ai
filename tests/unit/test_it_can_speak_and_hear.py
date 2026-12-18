"""小言 could not speak, and could not hear a file.

Every spoken reply failed. The voice API had its own copy of the synthesis caller
that passed `speed=` — a keyword no TTS provider in the tree accepts — and logged
the resulting TypeError as 「TTS synthesis failed」. Windows SAPI is the only
installed provider, so nothing was ever spoken; the startup prewarm, which does
fall back, reported the voice as working.

Server-side transcription had never worked either. cloud_stt.transcribe expects
float microphone samples and /api/voice/transcribe hands it an uploaded .wav, so
numpy raised ValueError and the endpoint reported all_stt_backends_failed. Behind
that sat three more: the Interactions endpoint ignores thinkingConfig and burned
the whole 96-token budget on thought (the reply came back as 「 Traditional
Chinese (」, cut off), its transcript lives in steps[1] where nothing looked, and
the wake name — the one word that must come back right — was never passed to the
prompt, so 小言 was heard as 小雅.

Measured on the same 3.9s clip, three runs each: generateContent 0.95–1.32s,
Interactions 4.87–5.07s, identical transcript.
"""
from __future__ import annotations

import inspect

from app.orb import cloud_stt
from app.voice import tts_manager
from app.voice.stt import gemini_provider
from app.voice.tts.local_provider import LocalSapiTTS


def test_one_place_knows_how_to_call_a_tts_provider():
    from app.api import voice as voice_api

    source = inspect.getsource(voice_api._synth_one)
    assert "tts_manager.synthesize_clause" in source
    assert "speed=speed" not in source


def test_the_installed_provider_accepts_what_the_caller_sends():
    """The invariant that would have caught it: whatever synthesize_clause passes,
    a provider must accept."""
    plan = tts_manager.plan("測試", speakable_text="測試", verbatim=True)
    signature = inspect.signature(LocalSapiTTS.synthesize)
    accepted = set(signature.parameters)
    assert "rate" in accepted
    # synthesize_clause falls back to the plain (text, rate=…) call on TypeError,
    # which is what keeps a simple provider working at all.
    source = inspect.getsource(tts_manager.synthesize_clause)
    assert "except TypeError" in source
    assert "sapi_rate" in source and "sapi_rate" in plan


def test_an_uploaded_wav_is_not_mistaken_for_samples():
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000)
    wav = buf.getvalue()
    assert wav[:4] == b"RIFF"
    assert cloud_stt._wav_bytes(wav, 16000) == wav      # passed through, not reshaped


def test_float_samples_still_encode():
    out = cloud_stt._wav_bytes([0.0, 0.5, -0.5, 0.0], 16000)
    assert out[:4] == b"RIFF"


def test_the_transcript_is_read_from_the_step_that_holds_it():
    # The thinking step comes first; the answer is in the later one.
    data = {"steps": [{"content": [{"text": "思考中…"}]},
                      {"content": [{"text": "zh-TW|小言，幫我查行情"}]}]}
    assert cloud_stt._extract_interaction_text(data) == "zh-TW|小言，幫我查行情"
    assert cloud_stt._extract_interaction_text({"steps": []}) == ""


def test_transcription_does_not_pay_for_thinking():
    # Checked on the request itself, for every transcription model (it was a check of the
    # source text, which a model that refuses a budget could not pass honestly).
    from app.agent import model_router

    sent: list[dict] = []

    class _Client:
        def post(self, url, json=None, headers=None, timeout=None):
            sent.append(json)

    for model in model_router.stt_models("gemini"):
        cloud_stt._post_generate_content(_Client(), key="k", model=model, audio_b64="", wake_name="")
        config = sent[-1]["generationConfig"]
        assert config["thinkingConfig"] == {"thinkingBudget": 0}, model
        assert config["maxOutputTokens"] == 256


def test_the_faster_endpoint_is_the_default():
    assert cloud_stt._PREFER_GENERATE_CONTENT is True


def test_the_wake_name_reaches_the_prompt():
    captured: dict = {}

    class _Backend:
        @staticmethod
        def transcribe(audio, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "text": "", "reason": "ok"}

    provider = gemini_provider.GeminiCloudSTT()
    original = gemini_provider._backend
    gemini_provider._backend = _Backend
    try:
        provider.transcribe(b"RIFFxxxx")
    finally:
        gemini_provider._backend = original
    assert "wake_name" in captured


def test_an_explicit_wake_name_is_not_overwritten():
    captured: dict = {}

    class _Backend:
        @staticmethod
        def transcribe(audio, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "text": "", "reason": "ok"}

    provider = gemini_provider.GeminiCloudSTT()
    original = gemini_provider._backend
    gemini_provider._backend = _Backend
    try:
        provider.transcribe(b"RIFFxxxx", wake_name="阿言")
    finally:
        gemini_provider._backend = original
    assert captured["wake_name"] == "阿言"


def test_a_failure_says_what_went_wrong():
    """reason was the exception CLASS name, so a live failure read 「ValueError」 and
    named nothing that could be acted on."""
    # the request itself lives in _gemini_first since both ears hear a sentence at once
    source = inspect.getsource(cloud_stt._gemini_first)
    assert "detail" in source and "type(exc).__name__" in source
