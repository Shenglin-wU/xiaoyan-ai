from app.voice.stt import registry


class _Provider:
    name = "fixture"

    def __init__(self, available=True):
        self._available = available

    def available(self):
        return self._available


def test_registry_limits_languages_to_zh_tw_zh_or_en():
    assert registry.normalize_language("zh-TW") == "zh-TW"
    assert registry.normalize_language("zh-Hant") == "zh"
    assert registry.normalize_language("en-US") == "en"
    assert registry.normalize_language("ja-JP") == "zh-TW"
    assert registry.normalize_language("ko-KR") == "zh-TW"


def test_registry_returns_only_available_candidates():
    items = (_Provider(False), _Provider(True))
    assert registry.available_providers(items) == (items[1],)


def test_registry_declares_one_voice_decision_owner(monkeypatch):
    monkeypatch.setattr(registry, "providers", lambda: ())
    assert registry.status()["decision_owner"] == "app.voice.acceptance.VoiceDecision"


def test_registry_orders_dedicated_cloud_before_fallbacks(monkeypatch):
    providers = registry.providers()
    assert providers[0].name in {"xiaoyan_stt_relay", "azure_speech_stt"}
    assert providers[1].name == "local_stt"
    assert providers[2].name == "gemini_cloud_stt"
