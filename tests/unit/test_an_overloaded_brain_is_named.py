"""A busy provider is not a broken connection, and the owner is told which it is."""
from __future__ import annotations

from app.agent import router


def test_overload_is_recognised():
    assert router._is_overloaded("gemini stream error (overloaded, 529): busy")
    assert not router._is_overloaded("HTTP Error 401: unauthorized")


def test_overload_gets_its_own_sentence(monkeypatch):
    monkeypatch.setattr("app.providers.provider_config.active_provider", lambda: "claude")
    text = router._brain_problem_phrase("overloaded")
    assert "Claude" in text and "忙" in text and "設定" in text
