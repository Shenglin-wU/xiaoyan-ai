"""Likes and replies within the hour's and the day's allowance, a fixed interval apart
(owner, 2026-11-15: 「要可以回覆留言按讚 … 操作不能太快 會讓使用者帳號被封鎖」; since M9-B,
2026-11-16, fixed limits only - nothing random, nothing made to look human). Nothing here
touches a real site: the clock and sleep are the test's own."""
from __future__ import annotations

import pytest

from app.agent import safety
from app.social import budget, pacing, replies


@pytest.fixture
def paced(monkeypatch, tmp_path):
    monkeypatch.setattr(pacing, "ENABLED", True)
    monkeypatch.setattr(budget.paths, "DATA_ROOT", tmp_path)
    pacing.reset()
    budget.reset()
    waited = []
    clock = {"t": 1000.0}

    def sleep(s):
        waited.append(s)
        clock["t"] += s

    def run(action, payload, name=""):
        return pacing.before(action, payload, address=lambda: "https://www.facebook.com/x",
                             name_of=lambda p: name, sleep=sleep, clock=lambda: clock["t"])

    yield run, waited
    pacing.reset()


@pytest.mark.parametrize("name,kind", [("讚", "like"), ("對王小明的留言說讚", "like"), ("Like", "like"),
                                       ("收回讚", "like"), ("回覆", ""), ("分享", ""), ("讚美詞產生器", "")])
def test_a_like_button_is_known_by_its_name(name, kind):
    assert pacing.social_kind("click", name) == kind
    assert pacing.social_kind("commit", "") == "reply"


def test_likes_keep_a_fixed_interval_and_are_counted(paced, monkeypatch):
    run, waited = paced
    t = {"now": 5000.0}
    monkeypatch.setattr(budget.time, "time", lambda: t["now"])
    assert run("act_by_ref", {"target_ref": "page:0:1"}, "讚") is None
    t["now"] += 2.0                                  # two seconds later, the next like
    waited.clear()
    assert run("act_by_ref", {"target_ref": "page:0:2"}, "讚") is None
    assert waited == [pytest.approx(budget.MIN_GAP["like"] - 2.0)]
    assert budget.counts("facebook", "like", t["now"]) == (2, 2)
    assert not hasattr(budget, "BREAK") and not hasattr(budget, "GAPS")


def test_the_hour_and_the_day_have_an_allowance(paced, monkeypatch):
    run, _waited = paced
    t = {"now": 50000.0}
    monkeypatch.setattr(budget.time, "time", lambda: t["now"])
    for i in range(budget.LIMITS["reply"][0]):
        budget.note("facebook", "reply", t["now"] - 60 * i)
    held = run("commit_action", {"target_ref": "page:0:9"})
    assert held and held["error_type"] == "social_hourly_limit" and "分鐘後" in held["error_message"]
    for i in range(budget.LIMITS["reply"][1]):
        budget.note("facebook", "reply", t["now"] - 3700 - 60 * i)
    held = run("commit_action", {"target_ref": "page:0:9"})
    assert held and held["error_type"] == "social_daily_limit" and "明天" in held["error_message"]
    assert budget.check("instagram", "reply") is None    # another platform has its own allowance


def test_a_reply_never_waits_the_time_a_person_would_take_to_type(paced, monkeypatch):
    run, waited = paced
    monkeypatch.setattr(budget, "wait_before", lambda platform, kind, now=None: 0.0)
    run("act_by_ref", {"target_ref": "page:0:3", "act": "fill", "text": "謝謝你的詢問，這間目前還在，週末可以約看屋喔"})
    waited.clear()
    run("commit_action", {"target_ref": "page:0:4"})
    assert waited == []


def test_the_count_is_kept_across_restarts(tmp_path, monkeypatch):
    monkeypatch.setattr(budget.paths, "DATA_ROOT", tmp_path)
    budget.note("threads", "like")
    assert (tmp_path / "social" / "actions.json").exists() and budget.today()["threads"]["like"] == 1


@pytest.mark.parametrize("plan,problem", [
    ([{"to": "A", "text": "謝謝支持！"}, {"to": "B", "text": "謝謝支持！"}], "幾乎一樣"),
    ([{"to": "A", "text": "詳情請看 https://example.com"}], "網址"),
    ([{"to": f"P{i}", "text": f"第 {i} 位朋友你好，有什麼想問的嗎"} for i in range(20)], "超過一小時"),
])
def test_replies_that_read_like_a_script_are_sent_back(plan, problem):
    found = replies.problems(plan)
    assert any(problem in p for p in found)
    verdict = safety.evaluate("social_reply_plan", {"platform": "facebook", "replies": plan})
    assert not verdict["allow"] and problem in verdict["explanation"]


def test_replies_written_for_each_comment_are_asked_about_once():
    plan = [{"to": "王小明", "text": "謝謝！三房那間還在，週六下午可以帶你看"},
            {"to": "陳小姐", "text": "車位是坡道平面的，有需要我再傳照片給妳"}]
    assert replies.problems(plan) == []
    from app.safety import action_authorization as aa

    aa.confirm("facebook", "王經理")          # the list names the account it goes out as
    verdict = safety.evaluate("social_reply_plan", {"platform": "facebook", "replies": plan})
    assert verdict["requires_confirmation"] and "王小明" in verdict["summary"]
    assert "先按那則留言的「讚」" in replies.notes_for_model("Facebook", plan, like=True)
