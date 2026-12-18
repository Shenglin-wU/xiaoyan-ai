"""Short text helpers (headline ranking, topic words, the reworded fixed reply, the
spoken acknowledgement) use a light model; measured 2026-10-24 the news list went
~12 s -> ~4.5 s. The FAST tier stays the brain's; speech to text stays on it too."""

from __future__ import annotations

from app.agent import model_availability, model_router


def test_helpers_get_the_light_model_not_the_brain_tier(monkeypatch):
    monkeypatch.setattr(model_availability, "unusable", lambda provider: [])
    assert model_router.light_model("gemini") == "gemini-3.5-flash"


def test_a_light_model_that_stopped_answering_falls_back_to_the_fast_tier(monkeypatch):
    monkeypatch.setattr(model_availability, "unusable", lambda provider: ["gemini-3.5-flash"])
    assert model_router.light_model("gemini") == model_router.select_model("gemini", model_router.FAST)


def test_the_environment_can_still_choose(monkeypatch):
    monkeypatch.setenv("XIAOYAN_MODEL_GEMINI_LIGHT", "gemini-x-test")
    assert model_router.light_model("gemini") == "gemini-x-test"


def test_a_provider_without_one_uses_its_fast_tier():
    assert model_router.light_model("openai") == model_router.select_model("openai", model_router.FAST)
