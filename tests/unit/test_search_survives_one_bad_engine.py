"""Two research turns (14 and 5 steps) died as 「搜尋服務暫時連不上」 while Google was
answering: ddgs's 「auto」 set includes Wikipedia/Grokipedia typeahead endpoints, one
raised ConnectError, Brave answered 429, and the whole search was reported failed."""
from __future__ import annotations

import sys
import types

import pytest

from app.research import web_search

ROW = {"title": "台股收盤", "href": "https://example.tw/a", "body": "…"}


def _fake_ddgs(monkeypatch, behaviour):
    calls = []

    class FakeDDGS:
        def text(self, query, region=None, max_results=None, backend=None):
            calls.append(backend)
            outcome = behaviour(backend)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=FakeDDGS))
    return calls


FIRST = set(web_search._BACKEND_WAVES[0])
SECOND = set(web_search._BACKEND_WAVES[1])


def test_real_web_engines_are_asked_not_auto(monkeypatch):
    calls = _fake_ddgs(monkeypatch, lambda backend: [ROW])
    assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    assert set(calls) <= FIRST, "only the first wave is asked when it answers"
    for engine in ("wikipedia", "grokipedia", "auto"):
        assert engine not in calls


def test_each_engine_is_asked_on_its_own(monkeypatch):
    """A grouped call gave up when one engine of the group would have answered alone
    (2026-10-25, ddgs 9.16 on a fresh install)."""
    calls = _fake_ddgs(monkeypatch, lambda backend: [ROW] if backend == "duckduckgo" else [])
    assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    assert all("," not in c for c in calls)


def test_a_failing_wave_falls_through_to_the_next(monkeypatch):
    calls = _fake_ddgs(monkeypatch, lambda backend: (
        ConnectionError("down") if backend in FIRST else [ROW]))
    assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    assert set(calls) & SECOND


def test_an_engine_the_installed_ddgs_lacks_is_not_asked(monkeypatch):
    """A name ddgs does not have quietly becomes 「auto」 (Wikipedia typeahead and all)."""
    calls = _fake_ddgs(monkeypatch, lambda backend: [] if backend != "yahoo" else [ROW])
    monkeypatch.setattr(web_search, "_engines_installed", lambda: {"yahoo", "duckduckgo", "brave"})
    assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    assert "yandex" not in calls and "google" not in calls


def test_everything_failing_is_still_reported_honestly(monkeypatch):
    _fake_ddgs(monkeypatch, lambda backend: ConnectionError("down"))
    with pytest.raises(ConnectionError):
        web_search._ddgs_backend("台股", 5, "tw-tzh")
    out = web_search.search("台股", backend=lambda *a: (_ for _ in ()).throw(ConnectionError("down")))
    assert out == {"ok": False, "error": "search_unavailable", "detail": "ConnectionError"}


def test_no_hits_anywhere_is_zero_not_a_failure(monkeypatch):
    _fake_ddgs(monkeypatch, lambda backend: [])
    assert web_search._ddgs_backend("沒有這種東西", 5, "tw-tzh") == []


# ---- an engine that keeps answering nothing is left alone for a while (2026-11-11) ------
# Installed log: Google and DuckDuckGo failed on every one of five searches - ten requests
# to services that had already said no.

def test_an_engine_that_failed_three_times_in_a_row_rests(monkeypatch):
    calls = _fake_ddgs(monkeypatch, lambda backend: [ROW] if backend == "yahoo" else ConnectionError("no"))
    for _ in range(web_search.REST_AFTER):
        assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    import time

    deadline = time.time() + 2.0
    while time.time() < deadline and len(web_search._FAILED) < len(FIRST) - 1:
        time.sleep(0.01)                       # the losing threads note their failure a moment later
    calls.clear()
    assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    assert calls == ["yahoo"], "the engines that kept failing were not asked again"


def test_an_engine_that_answers_is_back_at_once(monkeypatch):
    web_search._FAILED["yahoo"] = (2, 0.0)
    web_search._note_answer("yahoo", True)
    assert "yahoo" not in web_search._FAILED


def test_when_every_engine_rests_they_are_all_asked(monkeypatch):
    """A query that simply has no results must not switch the search off."""
    import time

    for name in web_search._BACKEND_WAVES[0]:
        web_search._FAILED[name] = (web_search.REST_AFTER, time.time() + 600)
    assert set(web_search._worth_asking(web_search._BACKEND_WAVES[0])) == FIRST
    calls = _fake_ddgs(monkeypatch, lambda backend: [ROW])
    assert web_search._ddgs_backend("台股", 5, "tw-tzh") == [ROW]
    assert set(calls) <= FIRST and calls


def test_the_rest_ends(monkeypatch):
    import time

    web_search._FAILED["google"] = (web_search.REST_AFTER, time.time() - 1)
    assert "google" in web_search._worth_asking(("google", "yahoo"))
