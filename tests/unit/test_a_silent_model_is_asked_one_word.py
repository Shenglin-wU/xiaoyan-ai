"""A new install's first sentence, on a free key (another person's computer, 2026-11-15;
reproduced the same hour in a fresh data folder): gemini-3.8-flash held the request 60 s,
the round stepped to 3.7-flash, which held it 60 s more - 134 s before a third model
answered. Both did not answer 「1+1」 either, while four other free models did in 1-8 s.

A model that sends nothing is asked one word beside the request. An answer: it is writing
(a long tool call streams nothing until it is whole), the wait goes on. No answer: the
round leaves now, for a model that answers the same word.
"""
from __future__ import annotations

import threading
import time
import urllib.error
from types import SimpleNamespace

import pytest

from app.agent import loop, model_availability
from app.agent.providers import gemini


class _Emitter:
    def emit(self, *a, **k):
        pass


def _provider(alive, *, answer_after=None):
    asked = []
    release = threading.Event()

    class P:
        name, model = "gemini", "model-a"

        def generate(self, messages, tools, on_delta=None, on_activity=None, **kw):
            release.wait(answer_after if answer_after is not None else 30)
            return SimpleNamespace(text="好", has_tool_calls=False, tool_calls=[], is_incomplete=False, usage={})

        def stalled_model_is_alive(self):
            asked.append(time.monotonic())
            return alive

    return P(), asked, release


def test_a_model_that_does_not_answer_one_word_is_left_at_once(monkeypatch):
    monkeypatch.setattr(loop, "SILENT_DOUBT_S", 0.3)
    marked = []
    monkeypatch.setattr(model_availability, "mark_silent", lambda p, m: marked.append((p, m)))
    provider, asked, release = _provider(False)
    began = time.monotonic()
    with pytest.raises(TimeoutError) as gone:
        loop._generate_with_heartbeat(provider, [], [{"name": "t"}], _Emitter(), None, timeout_s=20.0)
    release.set()
    assert time.monotonic() - began < 3.0 and len(asked) == 1
    assert loop._nothing_came_back(gone.value)          # the round may step to another model
    assert marked == [("gemini", "model-a")]


def test_a_model_that_answers_the_word_is_waited_for(monkeypatch):
    """Alive and writing a long tool call: nothing streams, and the wait goes on."""
    monkeypatch.setattr(loop, "SILENT_DOUBT_S", 0.2)
    provider, asked, _release = _provider(True, answer_after=1.0)
    resp = loop._generate_with_heartbeat(provider, [], [{"name": "t"}], _Emitter(), None, timeout_s=20.0)
    assert resp.text == "好" and len(asked) == 1


def test_no_verdict_changes_nothing(monkeypatch):
    monkeypatch.setattr(loop, "SILENT_DOUBT_S", 0.2)
    provider, asked, _release = _provider(None, answer_after=0.8)
    assert loop._generate_with_heartbeat(provider, [], [], _Emitter(), None, timeout_s=20.0).text == "好"
    assert len(asked) == 1


def test_a_quick_answer_is_never_doubted(monkeypatch):
    monkeypatch.setattr(loop, "SILENT_DOUBT_S", 0.5)
    provider, asked, _release = _provider(False, answer_after=0.05)
    assert loop._generate_with_heartbeat(provider, [], [], _Emitter(), None, timeout_s=20.0).text == "好"
    assert asked == []


def test_a_short_window_is_left_to_its_own_timeout(monkeypatch):
    """A wait that is over soon anyway is not doubled with a second request."""
    monkeypatch.setattr(loop, "SILENT_DOUBT_S", 0.3)
    provider, asked, release = _provider(False)
    with pytest.raises(TimeoutError):
        loop._generate_with_heartbeat(provider, [], [], _Emitter(), None, timeout_s=1.0)
    release.set()
    assert asked == []


# ── the one word ───────────────────────────────────────────────────────────────

class _Answer:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b"{}"


def _http(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


@pytest.mark.parametrize("outcome,verdict", [
    ("ok", True), (TimeoutError("timed out"), False), (_http(503), False), (_http(500), False),
    (_http(429), None), (_http(400), None), (_http(404), None), (OSError("no network"), None)])
def test_what_one_word_says_about_a_model(monkeypatch, outcome, verdict):
    def urlopen(req, timeout=None, context=None):
        if outcome == "ok":
            return _Answer()
        raise outcome

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert gemini.answers_now("model-a", "key") is verdict
    assert gemini.answers_now("model-a", "") is None      # no key: nobody is asked


def test_the_round_goes_to_a_model_that_answers(monkeypatch):
    said = {"m2": False, "m3": True, "m4": True}
    monkeypatch.setattr(gemini, "answers_now", lambda model, key, timeout=3.5: (
        time.sleep(0.05 if model == "m3" else 0.3) or said.get(model)))
    first, silent = gemini.awake_among(["m2", "m3", "m4"], "key")
    assert first == "m3"
    assert gemini.awake_among([], "key") == ("", [])
    monkeypatch.setattr(gemini, "answers_now", lambda model, key, timeout=3.5: False)
    first, silent = gemini.awake_among(["m2", "m3"], "key")
    assert first == "" and sorted(silent) == ["m2", "m3"]


def test_stepping_aside_skips_the_next_silent_model(monkeypatch):
    line = ["m1", "m2", "m3", "m4"]
    busy = []
    monkeypatch.setattr(model_availability, "mark_busy", lambda p, m: busy.append(m))
    monkeypatch.setattr(gemini, "_next_free_model",
                        lambda current, skip=(), **k: next((m for m in line if m != current and m not in skip), ""))
    monkeypatch.setattr(gemini, "awake_among", lambda models, key, timeout=3.5: ("m3", ["m2"]))
    p = gemini.GeminiAgentProvider.__new__(gemini.GeminiAgentProvider)
    p.model, p._walked, p._key = "m1", set(), "key"
    assert p.step_aside_from_a_stalled_model() == "m3" and p.model == "m3"
    assert busy == ["m1", "m2"] and "m2" in p._walked


# ── where the next turn starts ─────────────────────────────────────────────────

def test_a_silent_model_is_not_where_the_next_turn_starts_on_any_key(tmp_path, monkeypatch):
    chain = ("model-a", "model-b", "model-c")
    assert not model_availability.is_free_key("gemini")
    assert model_availability.start_model("gemini", "model-a", chain) == "model-a"
    model_availability.mark_silent("gemini", "model-a")
    assert model_availability.start_model("gemini", "model-a", chain) == "model-b"
    # Once it has answered again it is the brain again.
    monkeypatch.setattr(model_availability, "_now", lambda: time.time() + 300)
    model_availability._ANSWER_NOTED.clear()
    model_availability.mark_answered("gemini", "model-a")
    monkeypatch.setattr(model_availability, "_now", lambda: time.time() + 900 + 400)
    assert model_availability.start_model("gemini", "model-a", chain) == "model-a"


# ── the first sentence after the key is pasted ─────────────────────────────────

def test_a_snapshot_from_before_the_key_does_not_refuse_the_first_sentence(monkeypatch):
    """New install: the startup probe saw no key. The key is pasted, the first sentence
    is said - and it was refused on that old snapshot, with a reply that said the
    provider was fine (2026-10-27, 2026-11-15)."""
    from app.agent import router
    from app.providers import provider_config, provider_health

    before = {"any_ok": False, "brain_state": {"code": "missing_key"}, "providers": {"gemini": "missing_key"}}
    monkeypatch.setattr(provider_health, "_CACHE", {"data": before, "ts": time.monotonic()})
    monkeypatch.setattr(provider_config, "active_provider", lambda: "gemini")
    monkeypatch.setattr(provider_config, "get_active_key", lambda p=None: "")
    assert router._ai_brain_reachable() is False              # really no key: said at once
    monkeypatch.setattr(provider_config, "get_active_key", lambda p=None: "a-key-pasted-since")
    assert router._ai_brain_reachable() is True               # the key is there now


def test_an_old_snapshot_says_nothing(monkeypatch):
    from app.agent import router
    from app.providers import provider_health

    old = {"any_ok": False, "brain_state": {"code": "auth_error"}}
    monkeypatch.setattr(provider_health, "_CACHE",
                        {"data": old, "ts": time.monotonic() - provider_health.SNAPSHOT_KEEP_S - 5})
    assert provider_health.cached() is None and router._ai_brain_reachable() is True
    monkeypatch.setattr(provider_health, "_CACHE", {"data": old, "ts": time.monotonic()})
    assert router._ai_brain_reachable() is False              # a fresh refusal still fails fast
    provider_health.forget()
    assert provider_health.cached() is None
