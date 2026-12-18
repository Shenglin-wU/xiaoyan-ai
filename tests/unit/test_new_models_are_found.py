"""When Google ships a model, 小言 should find it, prove it, and use it.

Two things stopped that. The preference lists were written by hand, so a release
not on them was never even tried. And a verified choice expired after a day and
fell back to the older pinned default until the next restart - on this machine
the fast tier had been proven on gemini-3.8-flash and was running 3.5-flash five
days later. The list only nominates; a nominee must make a real tool call first.
"""
from __future__ import annotations

import pytest

from app.agent import model_availability as ma
from app.agent import model_router


@pytest.fixture(autouse=True)
def _clean():
    from app.db import database

    database.set_setting("model_availability", {})
    yield
    database.set_setting("model_availability", {})


LISTED = ["gemini-3.8-flash", "gemini-4.0-flash", "gemini-4.0-flash-lite", "gemini-4.0-flash-image",
          "gemini-3.9-flash", "gemini-3.1-pro-preview", "gemini-3.2-pro-preview", "gemini-3.2-pro",
          "gemini-3.1-pro-preview-customtools", "gemini-flash-latest"]


def test_only_newer_releases_of_the_same_family_are_nominated():
    assert ma.newer_than_known("gemini", "fast", LISTED) == ["gemini-4.0-flash", "gemini-3.9-flash"]
    assert ma.newer_than_known("gemini", "reasoning", LISTED) == ["gemini-3.2-pro",
                                                                  "gemini-3.2-pro-preview"]
    assert ma.newer_than_known("gemini", "vision", LISTED) == []
    assert ma.newer_than_known("openai", "fast", LISTED) == []


def test_nominees_go_first_for_the_brain_and_not_for_vision():
    ma._save({"gemini": {"listed": {"ids": LISTED, "at": ma._now()}}})
    assert ma.candidates("gemini", "fast", "gemini-3.5-flash")[:2] == ["gemini-4.0-flash",
                                                                      "gemini-3.9-flash"]
    vision = ma.candidates("gemini", "vision", "gemini-3.5-flash")
    assert "gemini-4.0-flash" not in vision and vision[0] == "gemini-3.5-flash"


def test_a_nominee_is_used_only_after_it_calls_a_tool(monkeypatch):
    ma._save({"gemini": {"listed": {"ids": LISTED, "at": ma._now()}}})
    asked = []

    def fake_probe(provider, model, **kw):
        asked.append((model, kw.get("needs_tools")))
        return model == "gemini-3.9-flash"

    monkeypatch.setattr(ma, "probe", fake_probe)
    outcome = ma.refresh("gemini", tiers=("fast",), defaults={"fast": "gemini-3.5-flash"})
    assert outcome["checked"]["fast"] == "gemini-3.9-flash"
    assert asked[0] == ("gemini-4.0-flash", True), "the brain tier is proven with a tool call"
    assert model_router.select_model("gemini", "fast") == "gemini-3.9-flash"
    assert "gemini-4.0-flash" not in ma.unusable("gemini"), "refusing a tool is not being gone"


def test_an_old_verdict_is_still_used_until_rechecked(monkeypatch):
    ma.remember("gemini", "fast", "gemini-3.8-flash")
    later = ma._now() + 8 * 24 * 3600
    monkeypatch.setattr(ma, "_now", lambda: later)
    assert ma.is_stale("gemini", "fast")
    assert ma.preferred("gemini", "fast") == "gemini-3.8-flash"
    assert model_router.select_model("gemini", "fast") == "gemini-3.8-flash"


def test_no_key_no_network_learns_nothing(monkeypatch):
    from app.providers import connectivity_probe

    monkeypatch.setattr(connectivity_probe, "list_models", lambda provider: None)
    ma._refresh_listing("gemini")
    assert ma.discovered("gemini", "fast") == []


class _Provider:
    model = ""

    def __init__(self, calls):
        self._calls = calls

    def build_initial_messages(self, *a, **k):
        return []

    def generate(self, messages, tools, **k):
        return type("R", (), {"text": "2", "tool_calls": self._calls if tools else []})()


def test_the_tool_probe_needs_a_tool_call(monkeypatch):
    monkeypatch.setattr("app.agent.providers.select.build_provider_for",
                        lambda name: (_Provider([]), ""))
    assert ma.probe("gemini", "m", needs_tools=True) is False
    assert ma.probe("gemini", "m") is True
    monkeypatch.setattr("app.agent.providers.select.build_provider_for",
                        lambda name: (_Provider(["call"]), ""))
    assert ma.probe("gemini", "m", needs_tools=True) is True


def test_the_recheck_is_weekly(monkeypatch):
    """Weekly, as asked: a daily re-proof spent tokens for nothing."""
    ma.remember("gemini", "fast", "gemini-3.8-flash")
    now = ma._now()
    monkeypatch.setattr(ma, "_now", lambda: now + 3 * 24 * 3600)
    assert not ma.is_stale("gemini", "fast")
    monkeypatch.setattr(ma, "_now", lambda: now + 8 * 24 * 3600)
    assert ma.is_stale("gemini", "fast")
    assert ma.RECHECK_SECONDS == 7 * 24 * 3600


def test_a_reordered_tier_is_rechecked_at_the_next_start(monkeypatch):
    """The reasoning tier was reordered to put 3.8-flash first; the cached Pro verdict
    would otherwise have kept answering for up to a week."""
    ma.remember("gemini", "reasoning", "gemini-3.1-pro-preview")
    assert not ma.is_stale("gemini", "reasoning")
    reordered = dict(ma.PREFERENCES["gemini"],
                     reasoning=("gemini-3.1-pro-preview",) + ma.PREFERENCES["gemini"]["reasoning"])
    monkeypatch.setitem(ma.PREFERENCES, "gemini", reordered)
    assert ma.is_stale("gemini", "reasoning")
    # A verdict written before orders were recorded is re-proven once, too.
    from app.db import database

    database.set_setting("model_availability", {"gemini": {"fast": {
        "model": "gemini-3.8-flash", "checked_at": ma._now()}}})
    assert ma.is_stale("gemini", "fast")
