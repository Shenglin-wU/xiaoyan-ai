"""News topic-normalization + headline-rank are trivial tasks — they MUST run on the FAST
(Flash) brain, not the provider's default deep (Pro) model. (Pro was 14–27s; Flash ~0.8s.)
Locks the model used at the call site so the 「列新聞」 path stays fast.
"""

from __future__ import annotations

from app.agent import model_router


def _capture_model(monkeypatch, call):
    """Run `call` with a fake provider and return (model_it_used, expected_fast_model)."""
    captured = {}

    class _Fake:
        name = "gemini"
        model = "gemini-2.5-pro"          # provider default = the SLOW model

        def build_initial_messages(self, system, user, history=None):
            return [{"role": "user", "content": user}]

        def generate(self, messages, tools=None, on_delta=None, on_activity=None):
            captured["model"] = self.model
            return type("R", (), {"text": "房地產"})()

    monkeypatch.setattr("app.agent.providers.select.build_provider_for",
                        lambda name: (_Fake(), ""))
    monkeypatch.setattr("app.db.database.get_setting",
                        lambda key, default=None: "gemini" if key == "ai_provider" else default)
    call()
    return captured.get("model"), model_router.select_model("gemini", model_router.FAST)


def test_news_topic_normalize_uses_flash(monkeypatch):
    from app.agent import news_topic

    news_topic._CACHE.clear()
    used, fast = _capture_model(monkeypatch, lambda: news_topic._default_llm_call("房地"))
    assert used == fast and "flash" in used.lower()        # Flash, not the default Pro


def test_news_rank_uses_flash(monkeypatch):
    from app.agent import news_rank

    used, fast = _capture_model(monkeypatch,
                                lambda: news_rank._default_llm_call("房地產", ["甲", "乙"]))
    assert used == fast and "flash" in used.lower()
