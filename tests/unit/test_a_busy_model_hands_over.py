"""A busy or closed Gemini model hands the turn to another model once.

Measured with a new AQ. key: gemini-3.8-flash (the brain) answered 503 「currently
experiencing high demand」 while 3.5-flash answered at once, and gemini-2.5-flash
answered 404 「no longer available to new users」. The fallback went to 「the fast
model」, which is often the same model as the brain, so it had nowhere to go.
"""

from __future__ import annotations

from app.agent.providers import gemini


def test_another_model_is_never_the_current_one(monkeypatch):
    from app.agent import model_availability, model_router

    monkeypatch.setattr(model_availability, "unusable", lambda provider: [])
    picks = {model_router.FAST: "gemini-3.8-flash", model_router.VISION: "gemini-3.5-flash"}
    monkeypatch.setattr(model_router, "select_model", lambda p, tier=None, **kw: picks.get(tier, ""))
    monkeypatch.setattr(model_availability, "candidates", lambda p, tier, d="": ["gemini-3.8-flash"])
    assert gemini._another_model("gemini-3.8-flash") == "gemini-3.5-flash"
    assert gemini._another_model("gemini-3.5-flash") == "gemini-3.8-flash"
    assert gemini._another_model("gemini-2.5-flash") == "gemini-3.8-flash"


def test_a_dead_model_is_not_offered(monkeypatch):
    from app.agent import model_availability, model_router

    monkeypatch.setattr(model_availability, "unusable", lambda provider: ["gemini-3.5-flash"])
    monkeypatch.setattr(model_router, "select_model", lambda p, tier=None, **kw: "gemini-3.5-flash")
    monkeypatch.setattr(model_availability, "candidates", lambda p, tier, d="": ["gemini-3.5-flash"])
    assert gemini._another_model("gemini-3.8-flash") == ""
