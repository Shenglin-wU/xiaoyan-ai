"""The owner's three speed choices (2026-11-07, 「三項都做」): fixed replies answered as
they are unless the owner said how they feel, the posting intent read by the light model,
and the posting page opened while the model thinks its first step."""

from __future__ import annotations

import threading
import time

from app.agent import executor, loop, natural_reply, preflight_gate
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results


def _fixed(text):
    return {"status": "已完成", "friendly_message": text, "steps": [], "meta": {"tool_loop": False}}


def test_a_fixed_reply_goes_out_as_it_is(monkeypatch):
    asked = []
    monkeypatch.setattr(natural_reply, "enabled", lambda: True)
    monkeypatch.setattr(natural_reply, "rephrase", lambda *a, **k: asked.append(a) or "改寫過")
    token = natural_reply.TURN_MESSAGE.set("3600 的百分之十五是多少？")
    try:
        env = _fixed("3600 的 15% 是 540。")
        natural_reply.naturalize(env)
    finally:
        natural_reply.TURN_MESSAGE.reset(token)
    assert env["friendly_message"] == "3600 的 15% 是 540。" and not asked


def test_a_feeling_still_gets_its_answer_first(monkeypatch):
    monkeypatch.setattr(natural_reply, "enabled", lambda: True)
    monkeypatch.setattr(natural_reply, "rephrase", lambda *a, **k: "辛苦了，3600 的 15% 是 540。")
    token = natural_reply.TURN_MESSAGE.set("好累喔，3600 的百分之十五是多少？")
    try:
        env = _fixed("3600 的 15% 是 540。")
        natural_reply.naturalize(env)
    finally:
        natural_reply.TURN_MESSAGE.reset(token)
    assert env["friendly_message"].startswith("辛苦了")


def test_the_intent_judgment_asks_the_light_model_and_puts_the_brain_back(monkeypatch):
    from app.agent import intent_judgment, model_router

    seen = []

    class P:
        name, model = "gemini", "brain-model"

        def build_initial_messages(self, system, user, history):
            return [user]

        def generate(self, messages, tools):
            seen.append(self.model)
            return ProviderResponse(text='{"goal":"讀","has_external_side_effect":false,"expected_outcome":"x"}')

    monkeypatch.setattr(model_router, "light_model", lambda name: "light-model")
    p = P()
    out = intent_judgment.judge("讀我的發文，學我的風格", llm_call=intent_judgment.make_caller(p))
    assert out["has_external_side_effect"] is False and seen == ["light-model"] and p.model == "brain-model"


def test_a_post_opens_its_page_while_the_model_thinks():
    from app.agent import router

    u = {"target_resolution": {"target_url": "https://www.threads.com/", "task_type": "social_post",
                               "platform": "threads"},
         "execution_strategy": {"web_first": True}}
    assert router._opens_while_thinking("幫我在脆發一篇今日新聞", u)
    research = dict(u, target_resolution={"target_url": "https://lvr.land.moi.gov.tw/", "task_type": "real_price"})
    assert not router._opens_while_thinking("查楊梅的實價登錄", research)


def test_the_first_browser_step_waits_for_the_page_and_hears_what_was_found(monkeypatch):
    opened = threading.Event()

    def open_page():
        time.sleep(0.3)
        opened.set()
        return {"stop": False, "note_addition": "已開啟並觀察目標頁：threads。"}

    ran = []
    monkeypatch.setattr(executor, "run_tool", lambda name, args, **kw: ran.append((name, opened.is_set()))
                        or results.ok("頁面讀好了", {}, verified=True))
    preflight_gate.start("pf-1", open_page)
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("web_search", {"query": "今日新聞"}, "1")]),
        ProviderResponse(tool_calls=[ToolCall("browser_snapshot", {}, "2")]),
        ProviderResponse(text="看好了。"),
    ])
    res = loop.run_tool_loop(provider, "幫我在脆發一篇今日新聞", conversation_id="pf-1")
    assert ran[0][0] == "web_search"                         # not a screen step: no wait needed
    assert ran[1] == ("browser_snapshot", True)              # waited until the page was open
    step = next(s for s in res["steps"] if s["tool"] == "browser_snapshot")
    assert "已開啟並觀察目標頁" in step["summary"]
    assert not preflight_gate.pending("pf-1")


def test_an_opening_that_hits_a_wall_ends_the_turn_with_its_message(monkeypatch):
    ran = []
    monkeypatch.setattr(executor, "run_tool", lambda name, args, **kw: ran.append(name)
                        or results.ok("x", {}, verified=True))
    preflight_gate.start("pf-2", lambda: {"stop": True, "envelope": {
        "status": "需要你處理", "friendly_message": "Threads 要先登入，登入後跟我說一聲。"}})
    provider = ScriptedProvider([ProviderResponse(tool_calls=[ToolCall("browser_snapshot", {}, "1")])])
    res = loop.run_tool_loop(provider, "幫我在脆發一篇今日新聞", conversation_id="pf-2")
    assert "要先登入" in res["friendly_message"] and ran == []


def test_percent_and_discount_are_computed_here():
    from app.agent.skills import calculate

    assert calculate.arithmetic("3600 的百分之十五是多少？")[1] == "540"
    assert calculate.arithmetic("3600的15%是多少")[1] == "540"
    assert calculate.arithmetic("1200 打八折是多少")[1] == "960"
    assert calculate.arithmetic("1200元打85折是多少")[1] == "1,020"
    assert calculate.arithmetic("我的成績是 85%") is None
