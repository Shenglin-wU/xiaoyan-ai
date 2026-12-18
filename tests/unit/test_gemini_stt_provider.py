from app.voice.stt import gemini_provider


def test_gemini_stt_adapter_delegates_to_existing_backend(monkeypatch):
    monkeypatch.setattr(gemini_provider._backend, "available", lambda: True)
    monkeypatch.setattr(
        gemini_provider._backend,
        "transcribe",
        lambda audio, **kwargs: {"ok": True, "text": "早安", "language": "zh-TW"},
    )

    provider = gemini_provider.GeminiCloudSTT()
    assert provider.available() is True
    assert provider.transcribe(b"audio", language="zh-TW") == {
        "ok": True,
        "text": "早安",
        "language": "zh-TW",
    }
