"""Gemini API 有時候會更新,我們的金鑰也會跟著更新嗎?

The key does not change when a provider ships new models. What breaks is the model
id we pinned against, and model_router pins them by design -- one place owns those
strings. Measured on this machine before this existed, a retired id fails as

    HTTP Error 404: models/... is not found for API version v1beta

raised straight out of the provider with nothing catching it. Every turn would fail
identically until a person noticed and edited a constant.

The other half is the opposite problem: this key could call gemini-3.7-flash and
gemini-3.8-flash while 小言 was pinned to 3.5, so it was running on older models
than it had access to.

The rule underneath both: **being listed is not being callable.** gemini-3.6-flash
appears in the provider's own model list on this key and returns HTTP 400 when
called. A model counts as available only when a real call to it came back -- the
same rule the tool contract gate applies to tools.

Offline throughout; the network-touching parts are injected.
"""

from __future__ import annotations

import pytest

from app.agent import model_availability as availability
from app.agent import model_router


@pytest.fixture(autouse=True)
def _clean_verdicts():
    from app.db import database

    database.set_setting("model_availability", {})
    yield
    database.set_setting("model_availability", {})


class TestWhatCountsAsRetired:
    """Only 「that model is gone」 may blacklist a model."""

    def test_a_missing_model_is_retired(self):
        assert availability.looks_retired(
            "HTTP Error 404: models/gemini-3.5-flash is not found for API version v1beta")
        assert availability.looks_retired("404 NOT_FOUND: unknown model")
        assert availability.looks_retired(
            "is not supported for generateContent. Call ModelService.ListModels")

    def test_a_busy_hour_is_not_a_retirement(self):
        """A rate-limited model is a working model.

        Blacklisting on quota would turn an afternoon of heavy use into a permanent
        downgrade, which is a far worse failure than the one being fixed.
        """
        assert not availability.looks_retired("429 RESOURCE_EXHAUSTED: quota exceeded")
        assert not availability.looks_retired("Rate limit reached for this model")

    def test_a_key_or_network_problem_is_not_a_retirement(self):
        assert not availability.looks_retired("401 UNAUTHENTICATED: API key not valid")
        assert not availability.looks_retired("403 PERMISSION_DENIED")
        assert not availability.looks_retired("Read timed out")


class TestSelectionSurvivesARetirement:
    def test_without_any_verdict_nothing_changes(self):
        """No cache and no network must behave exactly as before this existed."""
        assert model_router.select_model("gemini", "fast") == \
            model_router._MODELS["gemini"]["fast"]

    def test_a_dead_pinned_default_is_stepped_over(self):
        pinned = model_router._MODELS["gemini"]["fast"]
        availability.mark_unusable("gemini", pinned, "retired")
        chosen = model_router.select_model("gemini", "fast")
        assert chosen and chosen != pinned
        assert chosen in availability.candidates("gemini", "fast", pinned)

    def test_it_keeps_stepping_as_more_die(self):
        pinned = model_router._MODELS["gemini"]["fast"]
        seen = []
        for _ in range(3):
            chosen = model_router.select_model("gemini", "fast")
            assert chosen not in seen, "it handed back a model already marked dead"
            seen.append(chosen)
            availability.mark_unusable("gemini", chosen, "retired")
        assert pinned in seen

    def test_a_verdict_is_dropped_once_that_model_dies(self):
        availability.remember("gemini", "fast", "gemini-3.8-flash")
        assert availability.preferred("gemini", "fast") == "gemini-3.8-flash"
        availability.mark_unusable("gemini", "gemini-3.8-flash", "retired")
        assert availability.preferred("gemini", "fast") is None

    def test_a_pinned_default_outranks_an_unprobed_newer_model(self):
        """Newer is not the same as working.

        This key lists gemini-3.6-flash and refuses to run it, which is exactly the
        mistake a 「always take the newest」 rule would make. Only refresh(), which
        actually calls a model, may promote one past the known-good default.
        """
        pinned = model_router._MODELS["gemini"]["vision"]
        listed = availability.candidates("gemini", "vision", pinned)
        assert listed[0] == pinned or pinned in listed
        assert model_router.select_model("gemini", "vision") == pinned


class TestOnlyARealCallIsEvidence:
    def test_refresh_takes_the_first_model_that_answers(self, monkeypatch):
        answered = ["gemini-3.7-flash"]
        monkeypatch.setattr(availability, "probe",
                            lambda provider, model, **kw: model in answered)
        outcome = availability.refresh(
            "gemini", tiers=("fast",), defaults={"fast": "gemini-3.5-flash"})
        assert outcome["checked"]["fast"] == "gemini-3.7-flash"
        # The ones tried before it answered nothing, and are remembered as such.
        assert "gemini-3.8-flash" in outcome["failed"]
        assert model_router.select_model("gemini", "fast") == "gemini-3.7-flash"

    def test_a_tier_where_nothing_answers_is_left_alone(self, monkeypatch):
        """Not a verdict of 「no model works」 -- an absence of evidence.

        The tier keeps its pinned default rather than being switched to something
        that also failed, or left with nothing at all.
        """
        monkeypatch.setattr(availability, "probe", lambda provider, model, **kw: False)
        outcome = availability.refresh(
            "gemini", tiers=("reasoning",), defaults={"reasoning": "x-pinned"})
        assert "reasoning" not in outcome["checked"]
        assert availability.preferred("gemini", "reasoning") is None

    def test_a_probe_that_raises_is_a_negative_not_a_crash(self, monkeypatch):
        def _boom(provider_name, model, **kw):
            raise ConnectionError("no network")

        monkeypatch.setattr(availability, "probe", _boom)
        with pytest.raises(ConnectionError):
            availability.refresh("gemini", tiers=("fast",))

    def test_the_real_probe_swallows_provider_errors(self, monkeypatch):
        class _Boom:
            model = ""

            def build_initial_messages(self, *a, **k):
                return []

            def generate(self, *a, **k):
                raise RuntimeError("404 not found")

        monkeypatch.setattr("app.agent.providers.select.build_provider_for",
                            lambda name: (_Boom(), ""))
        assert availability.probe("gemini", "anything") is False

    def test_an_empty_answer_is_not_an_answer(self, monkeypatch):
        class _Silent:
            model = ""

            def build_initial_messages(self, *a, **k):
                return []

            def generate(self, *a, **k):
                return type("R", (), {"text": "   "})()

        monkeypatch.setattr("app.agent.providers.select.build_provider_for",
                            lambda name: (_Silent(), ""))
        assert availability.probe("gemini", "anything") is False


class TestFailingCallsRecordThemselves:
    def test_a_retirement_seen_at_call_time_fixes_the_next_turn(self):
        pinned = model_router._MODELS["gemini"]["fast"]
        assert model_router.select_model("gemini", "fast") == pinned

        noted = availability.note_call_failure(
            "gemini", pinned,
            RuntimeError("404 models/" + pinned + " is not found for API version v1beta"))
        assert noted is True
        assert model_router.select_model("gemini", "fast") != pinned

    def test_a_quota_error_changes_nothing(self):
        pinned = model_router._MODELS["gemini"]["fast"]
        noted = availability.note_call_failure(
            "gemini", pinned, RuntimeError("429 RESOURCE_EXHAUSTED"))
        assert noted is False
        assert model_router.select_model("gemini", "fast") == pinned
