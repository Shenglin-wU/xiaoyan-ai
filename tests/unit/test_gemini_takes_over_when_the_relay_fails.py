"""The website relay 502'd every utterance and nothing but local Whisper was left."""
from __future__ import annotations

from app.voice.stt import registry


def test_gemini_is_the_dedicated_recognizer_when_relay_and_azure_are_out(monkeypatch):
    from app.voice.stt import azure_provider, relay_provider

    monkeypatch.setattr(relay_provider.SpeechRelaySTT, "available", lambda self: False)
    monkeypatch.setattr(azure_provider.AzureSpeechSTT, "available", lambda self: False)
    monkeypatch.setattr(registry.GeminiDedicatedSTT, "available", lambda self: True)
    assert isinstance(registry.dedicated_provider(), registry.GeminiDedicatedSTT)


def test_the_relay_still_comes_first_when_it_is_switched_on_and_works(monkeypatch):
    from app.voice.stt import relay_provider

    monkeypatch.setattr(relay_provider.SpeechRelaySTT, "available", lambda self: True)
    chosen = registry.dedicated_provider()
    primary = getattr(chosen, "primary", chosen)
    assert isinstance(primary, relay_provider.SpeechRelaySTT)


def test_gemini_answers_as_ranked_candidates(monkeypatch):
    from app.voice import candidate_ranker
    from app.voice.stt import gemini_provider

    monkeypatch.setattr(gemini_provider._DEFAULT, "transcribe",
                        lambda audio, **kw: {"ok": True, "text": "幫我開啟 YouTube 播放音樂",
                                             "language": "zh-TW", "latency_s": 1.1})
    res = registry.GeminiDedicatedSTT().transcribe(b"x", cancel_event=None)
    ranked = candidate_ranker.rank_candidates(res["candidates"])
    assert ranked is not None and "YouTube" in ranked.normalized_transcript


def test_a_failed_gemini_call_gives_no_candidate(monkeypatch):
    from app.voice.stt import gemini_provider

    monkeypatch.setattr(gemini_provider._DEFAULT, "transcribe",
                        lambda audio, **kw: {"ok": False, "text": "", "reason": "timeout"})
    assert registry.GeminiDedicatedSTT().transcribe(b"x")["candidates"] == []


def test_an_unconfigured_site_is_not_retried_every_utterance():
    from types import SimpleNamespace

    from app.voice.stt import relay_provider as rp

    response = SimpleNamespace(json=lambda: {"ok": False, "error": "stt_service_not_configured"},
                               headers={})
    reason = rp._site_reason(response)
    assert reason == "stt_service_not_configured"
    assert rp._response_cooldown(response, reason) == 3600.0
    odd = SimpleNamespace(json=lambda: {"error": "<html>"}, headers={})
    assert rp._site_reason(odd) == ""


def test_the_backup_hears_the_same_utterance_when_the_relay_fails():
    class Fake:
        def __init__(self, name, result):
            self.name, self.result, self.calls = name, result, 0

        def available(self):
            return True

        def transcribe(self, audio, **kw):
            self.calls += 1
            return dict(self.result)

    relay = Fake("relay", {"ok": False, "reason": "stt_service_not_configured"})
    gemini = Fake("gemini", {"ok": True, "text": "幫我查天氣",
                             "candidates": [{"text": "幫我查天氣", "confidence": 0.85}]})
    out = registry.WithBackup(relay, gemini).transcribe(b"x", cancel_event=None)
    assert out["text"] == "幫我查天氣" and out["fallback_reason"] == "stt_service_not_configured"
    ok_relay = Fake("relay", {"ok": True, "text": "好", "candidates": [{"text": "好"}]})
    gemini.calls = 0
    registry.WithBackup(ok_relay, gemini).transcribe(b"x")
    assert gemini.calls == 0
