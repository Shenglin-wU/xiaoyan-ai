"""Owner, 2026-11-05: 「我希望他能更像人 人性化一點」. From the installed log: a reply that
ignored 「我現在很躁鬱」, a confirmation that read like a form, 「記住了：我平常使用繁體中文」
said back in the owner's own 我, and 「總和 57600000」 for prices said in 萬 with the
question about the odd one out left unanswered."""

from __future__ import annotations

import pytest

from app.agent import aside, confirmation_summary, natural_reply, tone_planner
from app.agent.skills import calculate


@pytest.mark.parametrize("text, felt", [
    ("幫我播放工作音樂吧 我現在很躁鬱", "down"),
    ("好累喔 提醒我十點睡覺", "down"),
    ("今天成交了 幫我記一下", "up"),
    ("幫我寫一篇開心的文章", ""),      # the article's mood, not the owner's
    ("壓力鍋怎麼用", ""),
    ("幫我查天氣", ""),
])
def test_how_the_owner_feels_is_read(text, felt):
    assert aside.feeling(text) == felt


def test_a_low_mood_is_answered_first_and_never_joked_about():
    plan = tone_planner.plan({}, user_text="我現在很躁鬱，幫我想一句開場白")
    assert plan["user_mood"] == "down" and not plan["humor_suitable"]
    assert "接住這份感受" in plan["directive"]


def test_a_fixed_reply_is_told_the_owner_feels_low():
    seen = {}

    def call(system, user):
        seen["system"], seen["user"] = system, user
        return "聽起來真的很煩，先放點音樂。" + "幫你從「工作音樂」裡挑了一首：Deep Focus，播起來了。"

    out = natural_reply.rephrase("幫你從「工作音樂」裡挑了一首：Deep Focus，播起來了。",
                                 "幫我播放工作音樂吧 我現在很躁鬱", call=call)
    assert "接住這份感受" in seen["user"] and "心情或狀態" in seen["system"]
    assert out.startswith("聽起來真的很煩")


def test_the_confirmation_is_asked_like_a_person():
    q = confirmation_summary.ask("一次搬移多個檔案：42 個檔案 → 房產專案")
    assert q == "先跟你確認一下：一次搬移多個檔案：42 個檔案 → 房產專案。要我動手嗎？"
    assert "需要你確認" not in q


def test_prices_said_in_wan_come_back_in_wan_and_the_odd_one_is_named():
    msg = calculate.run("這五筆成交價 980萬、1250萬、870萬、1560萬、1100萬，幫我看看平均落在哪、有沒有偏離很大的",
                        "c")["friendly_message"]
    assert "平均 1,152 萬" in msg and "總和 5,760 萬" in msg
    assert "比較偏離的是 1,560 萬" in msg
    calm = calculate.run("這幾筆 30、31、29、32 有沒有偏離的 算平均", "c")["friendly_message"]
    assert "沒有特別偏離的" in calm


def test_a_remembered_fact_is_said_back_about_the_owner(monkeypatch):
    from app.agent import router, user_memory

    monkeypatch.setattr(user_memory, "is_pure_remember", lambda m: True)
    monkeypatch.setattr(user_memory, "capture", lambda m: {"stored": [{"value": "我平常使用繁體中文"}]})
    monkeypatch.setattr(router, "_save_message", lambda *a, **k: None)
    env = router._remember_only("記住我平常使用繁體中文", "c")
    assert "記住了：你平常使用繁體中文" in env["friendly_message"]
