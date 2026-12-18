from __future__ import annotations

import pytest

from app.agent import router
from app.providers import provider_config, provider_health


@pytest.mark.parametrize(("provider", "display"), [
    ("gemini", "Gemini"),
    ("openai", "OpenAI"),
    ("claude", "Claude"),
    ("openrouter", "OpenRouter"),
])
def test_missing_key_names_only_selected_provider(monkeypatch, provider, display):
    monkeypatch.setattr(provider_config, "active_provider", lambda: provider)
    monkeypatch.setattr(provider_health, "check", lambda: {"active_status": "missing_key"})
    message = router._brain_problem_phrase("no_api_key")
    # Says where to paste a key; never names another provider (2026-10-22: no provider
    # named at all - 「請到設定頁輸入 Gemini 金鑰」 sent people to a page that is gone).
    assert "更換 AI 金鑰" in message and "設定頁" not in message
    for other in {"Gemini", "OpenAI", "Claude", "OpenRouter"} - {display}:
        assert other not in message


@pytest.mark.parametrize("status, fragment", [
    ("auth_error", "拒絕了這把金鑰"),
    ("rate_limited", "額度"),
    ("tls_error", "防毒"),
    ("network_error", "連線暫時不可用"),
])
def test_selected_provider_owns_each_error(monkeypatch, status, fragment):
    monkeypatch.setattr(provider_config, "active_provider", lambda: "openrouter")
    monkeypatch.setattr(provider_health, "check", lambda: {"active_status": status})
    message = router._brain_problem_phrase("provider_error")
    assert "OpenRouter" in message and fragment in message


def test_deterministic_time_does_not_probe_provider_without_key(monkeypatch):
    monkeypatch.setattr(
        provider_health,
        "check",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("deterministic route must not probe provider")
        ),
    )
    result = router.handle_chat("現在幾點", "providerless-deterministic")
    assert result is not None
    assert result["meta"]["route_class"] == "deterministic"
