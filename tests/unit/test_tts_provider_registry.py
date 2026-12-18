from __future__ import annotations


class _FakeProvider:
    name = "fake_tts"
    priority = 10

    def __init__(self, available: bool = True) -> None:
        self._available = available

    def available(self) -> bool:
        return self._available

    def diagnose(self) -> dict:
        return {"provider": self.name, "available": self._available, "reason": "ok"}


def test_tts_registry_status_has_stable_name_and_available(monkeypatch):
    from app.voice import tts_provider_registry as registry

    monkeypatch.setattr(registry, "all_providers", lambda: [_FakeProvider(True)])

    status = registry.status()

    assert status["available"] is True
    assert status["selected"] == "fake_tts"
    assert status["providers"][0]["name"] == "fake_tts"
    assert status["providers"][0]["provider"] == "fake_tts"


def test_tts_registry_status_keeps_unavailable_reason(monkeypatch):
    from app.voice import tts_provider_registry as registry

    monkeypatch.setattr(registry, "all_providers", lambda: [_FakeProvider(False)])

    status = registry.status()

    assert status["available"] is False
    assert status["selected"] is None
    assert status["providers"][0]["name"] == "fake_tts"
    assert status["providers"][0]["available"] is False
