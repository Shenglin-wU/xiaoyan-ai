"""The free-key backup chain grows by itself.

Owner, 2026-10-27: 「我們的備用模型要增加 而且要小言自動增加 只要發現Gemini 模型有新的就會主動
抓取來做」. A free key's allowance is per model, so each model it can call is another
day's worth of requests; the fixed chain in model_router was measured once and only
shrank as Google retired ids. Newer Flash / Flash-Lite models in the weekly model list
are asked one tool question each; those that answer join the chain, a model the key
cannot call (404 / 「limit: 0」) leaves it for a week.
"""

from __future__ import annotations

import urllib.error

from app.agent import model_availability as ma
from app.agent import model_router
from app.agent.providers import gemini

FIXED = ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3-flash-preview",
         "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-31b-it")
LISTED = ["gemini-2.5-flash", "gemini-flash-latest", "gemini-flash-lite-latest",
          "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts",
          "gemini-3.1-flash-lite-preview", "gemini-omni-flash-preview", "gemini-3.1-flash-image",
          "gemini-3.9-flash-preview", "gemini-4-flash", "gemini-3.8-flash-lite", "gemini-4-flash-lite-preview"]


def _listed(monkeypatch, ids=None):
    data = ma._load()
    data.setdefault("gemini", {})["listed"] = {"ids": list(ids if ids is not None else LISTED), "at": ma._now()}
    ma._save(data)
    monkeypatch.setattr(ma, "_refresh_listing", lambda provider: None)


def test_only_newer_flash_and_lite_releases_are_nominated_newest_first():
    assert ma.free_nominees(FIXED, LISTED) == [
        "gemini-4-flash", "gemini-4-flash-lite-preview", "gemini-3.9-flash-preview", "gemini-3.8-flash-lite"]
    # aliases, speech / picture variants, older or same-version ids are not new models
    assert not {"gemini-flash-latest", "gemini-3.8-flash-tts", "gemini-3.1-flash-lite-preview",
                "gemini-3.5-flash", "gemini-2.5-flash", "gemini-omni-flash-preview"} & set(
        ma.free_nominees(FIXED, LISTED))


def test_a_model_that_answers_a_tool_call_joins_the_chain_and_one_that_does_not_waits_a_month(monkeypatch):
    _listed(monkeypatch)
    asked = []

    def probe(model):
        asked.append(model)
        return model != "gemini-4-flash"

    out = ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=probe)
    assert len(asked) == ma.FREE_PROBES_PER_CHECK            # a few requests, not the whole list
    assert out["rejected"] == ["gemini-4-flash"]
    chain = ma.free_chain("gemini", FIXED)
    # new Flash first among the Flash models, new Lite first among the Lite ones, Gemma last
    assert chain == ("gemini-3.9-flash-preview", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3-flash-preview",
                     "gemini-4-flash-lite-preview", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                     "gemma-4-31b-it")
    # within the week nothing is asked again
    assert ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=probe) == {"skipped": "checked_this_week"}
    assert len(asked) == ma.FREE_PROBES_PER_CHECK


def test_next_week_the_rest_is_asked_and_a_refused_model_is_not(monkeypatch):
    now = [2_000_000_000.0]
    monkeypatch.setattr(ma, "_now", lambda: now[0])
    _listed(monkeypatch)
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: m != "gemini-4-flash")
    now[0] += ma.RECHECK_SECONDS + 1
    asked = []
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: asked.append(m) or True)
    assert asked == ["gemini-3.8-flash-lite"]
    assert "gemini-3.8-flash-lite" in ma.free_chain("gemini", FIXED)
    now[0] += ma.FREE_REJECTED_SECONDS
    asked.clear()
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: asked.append(m) or True)
    assert asked == ["gemini-4-flash"]                       # a month later it gets another try


def test_a_found_model_google_stops_listing_or_this_key_cannot_call_leaves_the_chain(monkeypatch):
    now = [2_000_000_000.0]
    monkeypatch.setattr(ma, "_now", lambda: now[0])
    _listed(monkeypatch)
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: True)
    assert "gemini-4-flash" in ma.free_chain("gemini", FIXED)
    ma.mark_unusable("gemini", "gemini-4-flash", "not_callable_with_this_key")
    assert "gemini-4-flash" not in ma.free_chain("gemini", FIXED)
    now[0] += ma.RECHECK_SECONDS + 1
    _listed(monkeypatch, [m for m in LISTED if m != "gemini-3.9-flash-preview"])
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: True)
    assert "gemini-3.9-flash-preview" not in ma.free_chain("gemini", FIXED)


def test_a_fixed_model_the_key_cannot_call_is_left_out_for_a_week_then_tried_again(monkeypatch):
    now = [2_000_000_000.0]
    monkeypatch.setattr(ma, "_now", lambda: now[0])
    ma.mark_unusable("gemini", "gemini-3.7-flash", "not_callable_with_this_key")
    now[0] += 2 * 24 * 3600                                  # past the one-day 「unusable」
    assert "gemini-3.7-flash" not in ma.unusable("gemini")
    assert "gemini-3.7-flash" not in ma.free_chain("gemini", FIXED)
    now[0] += ma.RECHECK_SECONDS
    assert "gemini-3.7-flash" in ma.free_chain("gemini", FIXED)


def test_a_busy_or_spent_model_is_not_retired(monkeypatch):
    ma.mark_busy("gemini", "gemini-3.7-flash")
    ma.mark_spent_today("gemini", "gemini-3-flash-preview")
    ma.mark_unusable("gemini", "gemini-3.5-flash-lite", "key_test_refused")
    assert ma.free_chain("gemini", FIXED) == FIXED


def test_answering_again_brings_a_retired_model_back(monkeypatch):
    ma.mark_unusable("gemini", "gemini-3.7-flash", "retired_or_unknown")
    assert "gemini-3.7-flash" not in ma.free_chain("gemini", FIXED)
    ma.mark_answered("gemini", "gemini-3.7-flash")
    assert "gemini-3.7-flash" in ma.free_chain("gemini", FIXED)


def test_the_router_and_the_walk_use_the_grown_chain(monkeypatch):
    _listed(monkeypatch, ["gemini-9-flash"])
    ma.refresh_free_chain("gemini", probe_fn=lambda m: True)
    chain = model_router.free_tier_chain("gemini")
    assert chain[0] == "gemini-9-flash" and chain[1:] == model_router.FREE_TIER_CHAIN["gemini"]
    first = model_router.FREE_TIER_CHAIN["gemini"][0]
    ma.mark_spent_today("gemini", first)
    assert gemini._next_free_model(first) == "gemini-9-flash"


def test_a_new_key_starts_from_nothing(monkeypatch):
    _listed(monkeypatch)
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: True)
    ma.mark_spent_today("gemini", "gemini-3.8-flash")
    ma.mark_unusable("gemini", "gemini-3.7-flash", "not_callable_with_this_key")
    ma.forget_key("gemini")
    assert ma.free_chain("gemini", FIXED) == FIXED and not ma.unusable("gemini")


def test_saving_a_different_key_forgets_the_old_ones_verdicts(monkeypatch):
    from app.api import settings
    from app.security import keystore

    stored = {"gemini": "AIza" + "O" * 35}
    monkeypatch.setattr(keystore, "get_api_key", lambda p: stored.get(p))
    monkeypatch.setattr(keystore, "save_api_key", lambda p, k: stored.__setitem__(p, k))
    monkeypatch.setattr(keystore, "has_api_key", lambda p: p in stored)
    forgot = []
    monkeypatch.setattr(ma, "forget_key", lambda p: forgot.append(p))
    settings.set_ai_key(settings.AiKeyRequest(provider="gemini", key=stored["gemini"]))
    assert forgot == []                                      # the same key saved again
    settings.set_ai_key(settings.AiKeyRequest(provider="gemini", key="AIza" + "N" * 35))
    assert forgot == ["gemini"]


def test_the_probe_asks_only_the_model_named(monkeypatch):
    """A 404 on the model probed must not walk to another model: that one's answer would
    prove nothing and spend its allowance."""
    from app.providers import http_client_factory

    calls = []

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            calls.append(url.split("/models/")[1].split(":")[0])
            raise urllib.error.HTTPError(url, 404, "models/gemini-4-flash is not found for API version v1beta",
                                         None, None)

    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    provider = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-4-flash")
    monkeypatch.setattr(provider, "sleep_alive", lambda s, alive=None: None)
    monkeypatch.setattr("app.agent.providers.select.build_provider_for", lambda name: (provider, ""))
    assert ma.probe("gemini", "gemini-4-flash", needs_tools=True) is False
    assert calls and set(calls) == {"gemini-4-flash"}


def test_a_probe_answered_by_another_model_is_not_a_yes(monkeypatch):
    class Walker:
        model = ""
        stay_on_model = False

        def build_initial_messages(self, system, user):
            return []

        def generate(self, messages, tools):
            self.model = "gemini-3.7-flash"                  # a provider that walked anyway
            return type("R", (), {"tool_calls": [{"name": "add_numbers"}], "text": ""})()

    walker = Walker()
    monkeypatch.setattr("app.agent.providers.select.build_provider_for", lambda name: (walker, ""))
    assert ma.probe("gemini", "gemini-4-flash", needs_tools=True) is False
    assert walker.stay_on_model is True


def test_a_model_that_could_not_be_asked_is_not_set_aside_for_a_month(monkeypatch):
    """A probe that met a busy server, a used minute or no network was a 「no」: the new
    model waited 30 days. And a found model that was only busy or out of today's allowance
    at the weekly check left the chain (review, 2026-11-11)."""
    now = [2_000_000_000.0]
    monkeypatch.setattr(ma, "_now", lambda: now[0])
    _listed(monkeypatch)
    out = ma.refresh_free_chain("gemini", fixed=FIXED,
                                probe_fn=lambda m: None if m == "gemini-4-flash" else True)
    assert out["undecided"] == ["gemini-4-flash"] and not out["rejected"]
    now[0] += ma.RECHECK_SECONDS + 1
    ma.mark_busy("gemini", "gemini-3.9-flash-preview")                 # found last week, busy now
    asked = []
    ma.refresh_free_chain("gemini", fixed=FIXED, probe_fn=lambda m: asked.append(m) or True)
    assert "gemini-4-flash" in asked                                    # asked again, a week on
    data = (ma._load().get("gemini") or {}).get("free_found") or {}
    assert "gemini-3.9-flash-preview" in data.get("models", [])         # still a found model


def test_what_a_failed_probe_says(monkeypatch):
    class _Busy(Exception):
        code = 503

    class _Gone(Exception):
        code = 404

    assert ma._could_not_ask(_Busy()) and not ma._could_not_ask(_Gone())
    assert ma._could_not_ask(TimeoutError("read timed out"))
    assert not ma._could_not_ask(ValueError("bad answer"))
