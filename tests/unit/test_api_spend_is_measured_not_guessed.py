"""「我的 API 還剩多少錢」 — answer the half that is knowable, name the half that isn't.

A normal API key cannot read an account balance. Anthropic's usage and cost
reports need an Admin key (sk-ant-admin...) over raw HTTP, OpenAI's cost endpoint
likewise, and Gemini has no billing API at all; only OpenRouter exposes a balance
to an ordinary key. So the balance is reported where a provider actually gives it
and pointed at the console where it doesn't — never estimated into a number.

The half 小言 owns is what it spent. Token counts came back on every response and
were dropped when the turn ended, so it could not answer even 「這個月花了多少」.
They are recorded now — and normalising them exposed a second defect: Gemini
reports promptTokenCount / candidatesTokenCount, which every consumer read as
zero, so the metrics panel had been showing no tokens for Gemini turns.
"""

from __future__ import annotations

import pytest

from app.agent import api_budget
from app.agent.providers.base import ProviderResponse
from app.runtime import api_usage


@pytest.mark.parametrize("raw,expected", [
    ({"promptTokenCount": 1200, "candidatesTokenCount": 300}, (1200, 300)),
    ({"prompt_tokens": 50, "completion_tokens": 10}, (50, 10)),
    ({"input_tokens": 7, "output_tokens": 3}, (7, 3)),
])
def test_every_provider_spelling_of_token_counts_is_understood(raw, expected):
    usage = ProviderResponse(usage=raw).usage
    assert (usage["input_tokens"], usage["output_tokens"]) == expected


def test_no_usage_stays_empty_rather_than_becoming_zeros():
    assert ProviderResponse().usage == {}


def test_spend_is_summed_from_recorded_turns(monkeypatch, tmp_path):
    monkeypatch.setattr(api_usage, "_path", lambda: tmp_path / "usage.jsonl")
    api_usage.record("claude", "claude-sonnet-5", {"input_tokens": 1_000_000,
                                                   "output_tokens": 100_000})
    summary = api_usage.summary()
    assert summary["turns"] == 1
    assert summary["total_usd_estimate"] == pytest.approx(2.0 + 1.0)
    assert summary["basis"] == "list_prices_estimate_not_billing"


def test_a_model_with_no_published_price_is_named_not_treated_as_free(monkeypatch, tmp_path):
    monkeypatch.setattr(api_usage, "_path", lambda: tmp_path / "usage.jsonl")
    api_usage.record("gemini", "some-unlisted-model", {"input_tokens": 5000,
                                                       "output_tokens": 500})
    summary = api_usage.summary()
    assert summary["total_usd_estimate"] == 0
    assert summary["models_without_a_price"] == ["some-unlisted-model"]
    assert summary["by_provider"]["gemini"]["input_tokens"] == 5000


def test_a_turn_with_no_tokens_is_not_recorded(monkeypatch, tmp_path):
    monkeypatch.setattr(api_usage, "_path", lambda: tmp_path / "usage.jsonl")
    api_usage.record("claude", "claude-sonnet-5", {})
    assert api_usage.summary()["turns"] == 0


@pytest.mark.parametrize("message", [
    "我的 API 還剩多少錢",
    "小言這個月花了多少",
    "API 餘額",
])
def test_the_question_is_recognised(message):
    assert api_budget.asks_about_budget(message) is True


@pytest.mark.parametrize("message", [
    "這間房子還剩多少貸款額度",
    "幫我查台北房價",
    "還剩多少時間",
])
def test_other_questions_about_remainders_are_not_taken(message):
    assert api_budget.asks_about_budget(message) is False


def test_the_balance_it_cannot_read_is_explained_not_guessed(monkeypatch):
    monkeypatch.setattr(api_budget.keystore, "has_api_key", lambda p: p == "claude")
    monkeypatch.setattr(api_budget, "_openrouter_balance",
                        lambda: {"available": False, "reason": "no_key"})
    report = api_budget.report()
    assert report["balances"]["claude"]["reason"] == "needs_admin_key"
    assert "console.anthropic.com" in report["balances"]["claude"]["where"]
    assert "openrouter" not in report["balances"], "no key means nothing to say"

    reply = api_budget.answer()
    assert "查不到" in reply and "管理員" in reply
    assert "US$" not in reply.split("至於")[-1], "no invented balance figure"
