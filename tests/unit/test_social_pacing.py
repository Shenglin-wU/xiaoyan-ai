"""Rate limits on web sites, and a post that is not cut off (2026-11-06; M9-B 2026-11-16).

The owner's Threads account was suspended a day after 小言 opened its pages seconds
apart; and on 2026-11-05 「幫我發布」 had found the Threads button when 「手機待機」 was
taken as a new task and the post never went out. Since M9-B the limits are fixed numbers
(how many pages, how often) and nothing waits to look like a person.
"""
from __future__ import annotations

import inspect

import pytest

from app.social import pacing


@pytest.fixture
def paced(monkeypatch):
    monkeypatch.setattr(pacing, "ENABLED", True)
    pacing.reset()
    clock = {"t": 1000.0}
    waits: list[float] = []

    def sleep(s):
        waits.append(s)
        clock["t"] += s

    def run(action, payload=None, address=""):
        return pacing.before(action, payload or {}, address=lambda: address,
                             sleep=sleep, clock=lambda: clock["t"])

    yield run, waits, clock
    pacing.reset()


def test_social_hosts_are_recognised_and_others_are_not():
    for url in ("https://www.threads.com/@x", "https://m.facebook.com/", "instagram.com/p/1",
                "https://x.com/home", "https://www.threads.net/"):
        assert pacing.is_social(url), url
    for url in ("https://mail.google.com/", "https://www.youtube.com/", "https://docs.google.com/forms",
                "https://notfacebook.com.evil.tw/"):
        assert not pacing.is_social(url), url


def test_clicks_typing_and_reading_never_wait_to_look_human(paced):
    run, waits, clock = paced
    assert run("open_url", {"url": "https://www.threads.com/"}) is None
    assert run("snapshot", {}, address="https://www.threads.com/") is None
    run("act_by_ref", {"act": "click", "target_ref": "r1"}, address="https://www.threads.com/")
    run("type", {"text": "hi"}, address="https://www.threads.com/")
    run("press_key", {"key": "Tab"}, address="https://www.threads.com/")
    assert waits == []


def test_nothing_random_and_no_pointer_moves_in_the_limits():
    source = inspect.getsource(pacing)
    assert "import random" not in source and "random." not in source
    assert not hasattr(pacing, "pointer_to") and not hasattr(pacing, "TYPING_S_PER_CHAR")
    assert "point_at" not in inspect.signature(pacing.before).parameters
    assert "機器人" not in inspect.getsource(pacing._say_why)


def test_social_page_opens_keep_a_fixed_gap_and_time_spent_counts(paced):
    run, waits, clock = paced
    run("open_url", {"url": "https://www.threads.com/"})
    run("open_url", {"url": "https://www.facebook.com/"})
    assert waits == [pytest.approx(pacing.MIN_OPEN_GAP)]     # the same gap every time
    waits.clear()
    clock["t"] += 30                                          # thought for half a minute
    run("open_url", {"url": "https://www.instagram.com/"})
    assert waits == []


def test_other_sites_have_a_shorter_gap_per_site_and_local_pages_none(paced):
    run, waits, clock = paced
    run("open_url", {"url": "https://mail.google.com/mail/u/0/"})
    run("open_url", {"url": "https://mail.google.com/mail/u/0/#inbox"})
    assert waits == [pytest.approx(pacing.LIGHT_OPEN_GAP)]
    waits.clear()
    run("open_url", {"url": "https://www.591.com.tw/"})       # another site: its own count
    assert waits == []
    run("open_url", {"url": "http://127.0.0.1:8800/"})
    run("open_url", {"url": "http://127.0.0.1:8800/x"})
    assert waits == []


def test_one_other_site_is_capped_per_hour(paced):
    run, waits, clock = paced
    for _ in range(pacing.HOURLY_SITE_OPEN_LIMIT):
        assert run("open_url", {"url": "https://docs.google.com/"}) is None
    held = run("open_url", {"url": "https://docs.google.com/"})
    assert held and held["error_type"] == "site_pace_limit" and "docs.google.com" in held["error_message"]
    assert run("open_url", {"url": "https://www.591.com.tw/"}) is None      # another site is its own count


def test_ai_chat_sites_get_the_strict_limits():
    for url in ("https://chatgpt.com/", "https://claude.ai/new", "https://gemini.google.com/app", "https://duck.ai/"):
        assert pacing.tier_of(pacing.host_of(url)) == "social", url


def test_pages_are_capped_per_hour(paced):
    run, waits, clock = paced
    for i in range(pacing.HOURLY_OPEN_LIMIT):
        assert run("open_url", {"url": f"https://www.facebook.com/{i}"}) is None
    refused = run("open_url", {"url": "https://www.instagram.com/"})
    assert refused and refused["error_type"] == "social_pace_limit"
    assert "分鐘後再繼續" in refused["error_message"] and "機器人" not in refused["error_message"]
    clock["t"] += 3601
    assert run("open_url", {"url": "https://www.instagram.com/"}) is None


def test_a_long_wait_is_said_in_plain_words_about_the_limit(paced, monkeypatch):
    run, waits, clock = paced
    said = []
    from app.agent import progress_bus

    monkeypatch.setattr(progress_bus, "report", lambda text, **k: said.append(text))
    run("open_url", {"url": "https://www.threads.com/"})
    run("open_url", {"url": "https://www.threads.com/activity"})
    assert said and "頻率上限" in said[0] and "真人" not in said[0] and "機器人" not in said[0]


def test_limits_failure_never_blocks_the_action(paced):
    run, waits, clock = paced

    def broken():
        raise RuntimeError("address bar unreadable")

    assert pacing.before("act_by_ref", {"act": "click"}, address=broken) is None


def test_runtime_router_applies_the_limits_before_acting(monkeypatch):
    from app.browser import runtime_router as rt

    calls = []
    monkeypatch.setattr(rt, "_backend", lambda mode: "existing_uia")
    monkeypatch.setattr(rt, "_existing_uia_execute", lambda a, p: calls.append(a) or {"success": True})
    monkeypatch.setattr(pacing, "before", lambda a, p, **k: (
        {"success": False, "error_type": "social_pace_limit", "error_message": "x"}
        if a == "open_url" else None))
    r = rt.execute("open_url", {"url": "https://www.threads.com/"})
    assert r["error_type"] == "social_pace_limit" and calls == []
    assert rt.execute("scroll", {"direction": "down"})["success"] and calls == ["scroll"]
    assert not hasattr(rt, "_point_at_target")


# ── a post being published is not cut off by the next sentence ──

def _running(monkeypatch, running_text: str, *, button_found: bool = False):
    from app.agent import cancellation, interrupt_controller as ic

    monkeypatch.setattr(ic, "_last_user_message", lambda cid: (running_text, 20.0))
    cancellation.start("conv-post")
    if button_found:
        cancellation.mark_about_to_post("conv-post")
    return ic


def test_a_new_request_waits_while_the_post_button_is_about_to_be_pressed(monkeypatch):
    from app.agent import cancellation

    ic = _running(monkeypatch, "幫我發布", button_found=True)
    r = ic.handle("conv-post", "手機待機")
    assert r["handled"] is False and r["waits_for_running"] and r["task_running"]
    assert "發好" in r["reply"]
    assert cancellation.status("conv-post")["state"] == cancellation.RUNNING


def test_earlier_in_a_post_the_newest_request_still_takes_over(monkeypatch):
    from app.agent import cancellation

    ic = _running(monkeypatch, "幫我在脆發一篇房地產文章")
    r = ic.handle("conv-post", "幫我查明天台北天氣")
    assert r["handled"] and r["type"] == ic.NEW_TASK


def test_the_loop_marks_the_post_when_its_button_is_found():
    from types import SimpleNamespace

    from app.agent import cancellation, loop

    cancellation.start("conv-mark")
    ctx = {"publish": {"publish_authorized": True}}
    found = SimpleNamespace(success=True, executed=True, verified=True, error_type="",
                            data={"candidate": {"ref": "r1", "label": "發佈"}},
                            verification_evidence=[])
    loop._track_publish(ctx, "conv-mark", "browser_find_primary_commit_action", found)
    assert cancellation.about_to_post("conv-mark")
    cancellation.start("conv-unauth")
    loop._track_publish({"publish": {}}, "conv-unauth", "browser_find_primary_commit_action", found)
    assert not cancellation.about_to_post("conv-unauth")


def test_stop_words_still_stop_the_post(monkeypatch):
    from app.agent import cancellation

    ic = _running(monkeypatch, "幫我在脆發一篇房地產文章", button_found=True)
    r = ic.handle("conv-post", "先不要發")
    assert r["handled"] and r["type"] == ic.ABORT_PUBLISH
    assert cancellation.publish_revoked("conv-post")


def test_a_running_draft_is_still_taken_over(monkeypatch):
    from app.agent import cancellation

    ic = _running(monkeypatch, "幫我寫一篇房地產文章")
    r = ic.handle("conv-post", "幫我查明天台北天氣")
    assert r["handled"] and r["type"] == ic.NEW_TASK
    assert cancellation.status("conv-post")["state"] == cancellation.CANCELLING


# ── 「快點關閉你的麥克風收音」 answered 「已經停止」 while it kept listening (2026-11-05) ──

@pytest.mark.parametrize("text", ["快點關閉你的麥克風收音", "先把收音關掉", "趕快把麥克風關掉吧",
                                  "小言你可以關閉收音嗎", "現在關掉麥克風好嗎"])
def test_urged_mic_off_sentences_reach_the_switch(text):
    from app.agent import voice_control_intent as v

    assert v.classify(text) == v.DISABLE


@pytest.mark.parametrize("text", ["把影片聲音關掉", "快點幫我關掉YouTube", "先把音樂關掉", "關閉提醒"])
def test_other_things_switched_off_are_not_the_mic(text):
    from app.agent import voice_control_intent as v

    assert v.classify(text) is None


def test_a_reply_claiming_the_mic_is_off_needs_the_switch():
    from app.agent import completion_claim as c

    for said in ("BOSS，我已經停止語音收音了。有需要隨時文字找我。", "麥克風已經關閉了", "好，我不會再收音了",
                 "已經幫你關掉麥克風"):
        assert c.claims_a_voice_switch(said), said
    for said in ("要我幫你關掉麥克風嗎？", "已經幫你把影片暫停了", "YouTube 分頁已經關掉了"):
        assert not c.claims_a_voice_switch(said), said
    assert c.step_switched_voice({"tool": "voice_switch", "success": True})
    assert not c.step_switched_voice({"tool": "voice_switch", "success": False})
