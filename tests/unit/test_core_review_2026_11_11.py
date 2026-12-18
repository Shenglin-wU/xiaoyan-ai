"""Core-logic review, 2026-11-11 (owner: 「檢查底層邏輯 以及LOG 是否有可優化的功能」).

Two read-only reviews (the provider layer; learning / context / web chats). Each finding
was traced in the code before it was fixed; one test per finding here.
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from app.agent import model_availability, model_router
from app.agent.providers import gemini

DAILY = ('{"error": {"code": 429, "message": "Quota exceeded for metric: free_tier_requests, limit: 20'
         '\nPlease retry in 35.2s.", "status": "RESOURCE_EXHAUSTED", "details": [{"violations": [{"quotaId": '
         '"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}')
MINUTE = ('{"error": {"code": 429, "message": "Quota exceeded ... Please retry in 7s.", "details": [{"violations": '
          '[{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}]}}')


class _Answer:
    def read(self):
        return json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ---- the provider layer ---------------------------------------------------------------


def test_a_server_error_from_every_model_ends_instead_of_going_round(monkeypatch):
    """500 / 502 / 504 mark no model busy, and the fallback picker forgot which models
    this turn had already asked: two models were asked in turn, with no pause, until the
    turn's time ran out (40 requests in the review's probe)."""
    from app.providers import http_client_factory

    asked = []

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            asked.append(url.split("/models/")[1].split(":")[0])
            raise urllib.error.HTTPError(url, 500, '{"error": {"code": 500, "status": "INTERNAL"}}', None, None)

    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    monkeypatch.setattr(model_availability, "_now", lambda: 7_000_000.0)
    monkeypatch.setattr(model_router, "fits_brain_only", lambda size: False)     # a browser turn: no Gemma
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.5-flash")
    monkeypatch.setattr(p, "sleep_alive", lambda s, alive=None: None)
    with pytest.raises(Exception):
        p.generate(p.build_initial_messages("hi", "hi"), [])
    chain = [m for m in model_router.free_tier_chain("gemini") if not model_router.brain_only(m)]
    # Each model once on the walk, then the bounded retries on the last one - never dozens.
    assert len(asked) <= len(chain) + 6, asked
    walked = asked[:len(set(asked))]
    assert len(set(walked)) == len(walked)


def test_a_helper_asks_every_free_model_before_giving_up(monkeypatch):
    """Model A: this minute is used. Model B: today is spent. The walk then handed A back
    (it skipped nothing), A had been asked, and the footage look failed 「no free model
    left today」 with four models never asked."""
    asked = []
    chain = [m for m in model_router.free_tier_chain("gemini") if not model_router.brain_only(m)]

    def fake_urlopen(req, timeout=0, context=None):
        model = req.full_url.split("/models/")[1].split(":")[0]
        asked.append(model)
        if len(asked) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(MINUTE.encode()))
        if len(asked) == 2:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(DAILY.encode()))
        return _Answer()

    monkeypatch.setattr(model_availability, "_now", lambda: 8_000_000.0)
    monkeypatch.setattr(gemini, "_MINUTE_OUT", {})
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = gemini.generate_once(chain[0], b"{}", "AQ.fake", timeout=5)
    assert out["candidates"][0]["content"]["parts"][0]["text"] == "ok"
    assert len(asked) == 3 and len(set(asked)) == 3, asked
    # The used minute is remembered, so the next helper call does not start on that model.
    assert chain[0] in gemini.minute_used_up()


def test_the_brains_busy_marks_do_not_silence_speech(monkeypatch):
    """Speech wrote only a 20 s rest for a busy model - but READ the brain's marks, which
    last a quarter of an hour: a 503 storm in the server left the orb with no cloud
    recogniser at all."""
    from app.orb import cloud_stt

    monkeypatch.delenv("XIAOYAN_STT_MODEL", raising=False)
    monkeypatch.setattr(model_availability, "_now", lambda: 9_000_000.0)
    monkeypatch.setattr(gemini, "_MINUTE_OUT", {})
    before = cloud_stt._models()
    assert before
    for model in before:
        model_availability.mark_busy("gemini", model)
    assert set(before) <= set(model_availability.unusable("gemini"))       # the brain skips them
    assert cloud_stt._models()[:len(before)] == before                      # speech still asks
    model_availability.mark_spent_today("gemini", before[0])               # a spent day still counts
    assert before[0] not in cloud_stt._models()


def test_a_reply_already_being_spoken_is_not_asked_again_on_another_model():
    """A stall after the first sentence went to the voice was sent to another model: the
    owner heard the opening twice, in different words."""
    from app.agent import loop as loop_module
    from app.agent.providers.scripted import ScriptedProvider

    asked = []

    class _StopsMidAnswer(ScriptedProvider):
        model = "m0"

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            asked.append(self.model)
            gone = TimeoutError("provider stalled (20.0s idle / 180s total)")
            gone.said_early = True
            raise gone

        def step_aside_from_a_stalled_model(self):
            self.model = f"m{len(asked)}"
            return self.model

    loop_module.run_tool_loop(_StopsMidAnswer([]), "幫我想幾個推廣管道")
    assert asked[:1] == ["m0"] and "m1" not in asked[:2]


def test_which_limit_stopped_the_turn_is_said_as_it_is():
    """Any 429 after finished work was 「Google 免費金鑰今天的額度用完了」 - also the paid
    key's own spending cap and a minute's limit."""
    from app.agent import loop as loop_module

    class _Refused(Exception):
        code = 429

        def __init__(self, reason):
            super().__init__("429")
            self.reason = reason

    steps = [{"success": True, "tool": "video_edit", "summary": "影片剪好了"}]
    day = loop_module._kept_when_allowance_ran_out(steps, _Refused(DAILY))
    minute = loop_module._kept_when_allowance_ran_out(steps, _Refused(MINUTE))
    assert "今天的額度" in day and "影片剪好了" in day
    assert "今天的額度" not in minute and "一分鐘" in minute and "影片剪好了" in minute
    cap = ('{"error": {"code": 429, "message": "Your project has exceeded its monthly spending cap.", '
           '"status": "RESOURCE_EXHAUSTED"}}')
    if gemini.spend_cap_reached(cap):
        said = loop_module._kept_when_allowance_ran_out(steps, _Refused(cap))
        assert "上限" in said and "今天的額度" not in said


def test_a_refused_thinking_setting_is_kept_only_once_the_retry_answers(monkeypatch):
    """A 400 「invalid argument」 was written down as 「this model takes no thinking budget」
    at once, for a month and every process, and taken back only if the very next answer
    was another 400. A retry that met a used minute left the fact standing."""
    from app.agent import model_facts

    learned = gemini._NO_THINKING_BUDGET
    gemini.try_without_budget("some-flash")
    assert "some-flash" in learned                                   # asked without it, for now
    assert model_facts.known("gemini", "some-flash", model_facts.NO_THINKING_BUDGET) is not True
    learned._trial["some-flash"] = 0.0                               # the trial runs out unproved
    assert "some-flash" not in learned
    gemini.try_without_budget("other-flash")
    gemini.budget_refusal_proved("other-flash")                      # it answered without it
    assert model_facts.known("gemini", "other-flash", model_facts.NO_THINKING_BUDGET) is True
    gemini.budget_refusal_proved("never-tried")                      # nothing on trial: nothing kept
    assert "never-tried" not in learned
