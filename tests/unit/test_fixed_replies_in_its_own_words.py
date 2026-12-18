"""A rule-driven reply is said in 小言's own words, and only when its facts survive.

「好，今天下午3點我會提醒你：收衣服。這是一次性的…」 was the same sentence every time;
the owner asked for something that talks like an AI. The rule still decides; the fast
model rewrites the sentence, and the rewrite is checked before it is used.
"""
from __future__ import annotations

import time

from app.agent import natural_reply as nr

DRAFT = "好，今天下午3點我會提醒你：收衣服。不想要了就說「收衣服不用做」。"


def _env(text=DRAFT, **extra):
    return {"friendly_message": text, "status": "已完成", "meta": {"reason": "one_off_created",
                                                                 "tool_loop": False}, **extra}


def test_a_rewrite_that_keeps_every_fact_is_used():
    env = _env()
    nr.naturalize(env, call=lambda s, u: "下午3點叫你收衣服喔；不需要就跟我說「收衣服不用做」。")
    assert env["friendly_message"].startswith("下午3點叫你收衣服")
    assert env["meta"]["naturalized_from"] == "fixed_reply"


def test_a_changed_or_invented_number_falls_back_to_the_fixed_reply():
    for bad in ("下午三點叫你收衣服，不需要就說「收衣服不用做」。",          # 3 became 三
                "下午3點叫你收衣服，5分鐘前再提醒一次。「收衣服不用做」",   # invented 5
                "下午3點叫你收衣服。"):                                     # dropped the quote
        env = _env()
        nr.naturalize(env, call=lambda s, u, bad=bad: bad)
        assert env["friendly_message"] == DRAFT, bad


def test_no_model_or_a_slow_one_leaves_the_fixed_reply():
    env = _env()
    nr.naturalize(env, call=lambda s, u: None)
    assert env["friendly_message"] == DRAFT

    def slow(s, u):
        time.sleep(nr.TIMEOUT_S + 2)
        return "太晚了"

    started = time.monotonic()
    env = _env()
    nr.naturalize(env, call=slow)
    assert env["friendly_message"] == DRAFT and time.monotonic() - started < nr.TIMEOUT_S + 1.5


def test_what_is_not_rewritten():
    assert not nr.should_rephrase(_env(confirmation={"summary": "刪除"}))
    assert not nr.should_rephrase({**_env(), "metrics": {"llm_rounds": 2}})
    assert not nr.should_rephrase(_env("x" * 400))
    assert not nr.should_rephrase(_env("找到這些：\n・a.txt\n・b.txt\n・c.txt"))
    once = _env()
    nr.naturalize(once, call=lambda s, u: "下午3點叫你收衣服；不要就說「收衣服不用做」。")
    assert not nr.should_rephrase(once)


def test_the_test_suite_has_it_switched_off_and_production_on():
    import os

    assert os.environ.get("XIAOYAN_NATURAL_REPLIES") == "0" and not nr.enabled()
    from pathlib import Path

    assert "natural_reply.naturalize(envelope)" in Path("app/agent/router.py").read_text(encoding="utf-8")
