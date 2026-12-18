"""Integration round 2026-12-04: the Page composer workflow across a follow-up, and the
recovery tracker reading the page that comes back with a browser action.

1. 「幫我在指定的 Facebook 粉專寫一篇貼文…先不要發布」 names no Page: 小言 asks which, and the
   answer (「好宅日常」) is the turn that does the work. Read alone the answer was no Page
   request, so the check of the posting identity before typing and the check at the end were
   gone on exactly that turn. The workflow is now kept in the conversation's Task State and
   carried to a short follow-up (composer_workflow.for_turn); an explicit 「發布」 ends it and
   goes through the ordinary publish authorization.
2. Since 2026-11-12 every browser action returns the page as it is afterwards (`page_after`)
   and the model rarely looks again - but recovery.Tracker learned the screen only from
   explicit looks, so in browser work it never knew which page an action came from and the
   same action on the same page was never noticed.

Offline: scripted model, stand-in tools, nothing touches a browser.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import executor, loop, progress, recovery, router, safety, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.db import database
from app.social import composer_workflow as cw
from app.tools import results

UNNAMED = "小言，幫我在指定的 Facebook 粉專寫一篇貼文，內容你決定，放進發文框，先不要發布。"
NAMED = "幫我在 Facebook 粉專「好宅日常」寫一篇貼文，內容你決定，放進發文框，先不要發布。"


# ---- 1. the workflow across a follow-up ----------------------------------------------------
def _prior(page: str = "", at: float = 1000.0) -> dict:
    return {"composer_workflow": {"workflow": cw.WORKFLOW, "platform": "facebook", "kind": "page",
                                  "page_name": page, "at": at}}


def test_the_owners_own_words_make_the_workflow():
    wf = cw.for_turn(UNNAMED, None, now=1.0)
    assert wf["workflow"] == cw.WORKFLOW and wf["page_name"] == ""
    assert cw.for_turn(NAMED, None, now=1.0)["page_name"] == "好宅日常"


@pytest.mark.parametrize("answer, page", [("好宅日常", "好宅日常"), ("「好宅日常」", "好宅日常"),
                                          ("是好宅日常粉專", "好宅日常"), ("粉專「好宅日常」", "好宅日常"),
                                          ("就是好宅日常", "好宅日常")])
def test_the_answer_to_which_page_names_the_page(answer, page):
    wf = cw.for_turn(answer, _prior(), now=1100.0)
    assert wf and wf["page_name"] == page


@pytest.mark.parametrize("follow_up", ["好", "OK", "繼續", "再試一次", "可以", "不用了", "等一下"])
def test_a_plain_follow_up_carries_the_workflow_without_becoming_a_page_name(follow_up):
    wf = cw.for_turn(follow_up, _prior(), now=1100.0)
    assert wf and wf["page_name"] == ""
    named = cw.for_turn(follow_up, _prior("好宅日常"), now=1100.0)
    assert named["page_name"] == "好宅日常"


@pytest.mark.parametrize("text", ["發布", "幫我發布", "明天早上九點發", "幫我把桌面的照片按日期分資料夾整理好",
                                  "幫我查明天台北天氣"])
def test_a_publish_or_a_new_request_ends_the_workflow(text):
    assert cw.for_turn(text, _prior("好宅日常"), now=1100.0) is None


def test_the_workflow_does_not_outlive_its_time():
    assert cw.for_turn("好宅日常", _prior(at=0.0), now=cw.CARRY_S + 1.0) is None


class _Writer:
    name, model = "openai", "x"

    def build_initial_messages(self, system, user, history=None):
        return [{"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        return ProviderResponse(text="端午節快樂！祝大家平安順心。")


@pytest.fixture
def turn_fakes(monkeypatch):
    seen = {"loop": [], "fill": 0, "commit": 0}
    monkeypatch.setattr(router, "select_provider", lambda: (_Writer(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_web_preflight", lambda *a, **k: {"stop": False, "note_addition": ""})
    monkeypatch.setattr("app.browser.web_task_entry.run", lambda **k: {"result": "observed"})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda *a, **k: seen.__setitem__("fill", seen["fill"] + 1) or {"result": "success"})
    monkeypatch.setattr("app.browser.external_commit_executor.commit",
                        lambda **k: seen.__setitem__("commit", seen["commit"] + 1) or {"result": "success"})

    def fake_loop(provider, message, **k):
        seen["loop"].append({"profile": k.get("task_profile") or {}, "note": k.get("context_note") or ""})
        return {"status": progress.DONE, "friendly_message": "是哪一個粉專？", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {}}

    monkeypatch.setattr("app.agent.loop.run_tool_loop", fake_loop)
    return seen


def test_the_page_named_in_the_answer_is_the_workflows_page(turn_fakes):
    conv = "cw-" + uuid.uuid4().hex
    router.handle_chat(UNNAMED, conv)
    assert turn_fakes["loop"][-1]["profile"]["composer_workflow"]["page_name"] == ""
    router.handle_chat("好宅日常", conv)

    last = turn_fakes["loop"][-1]
    wf = last["profile"]["composer_workflow"]
    assert wf and wf["workflow"] == cw.WORKFLOW and wf["page_name"] == "好宅日常"
    assert "粉專「好宅日常」" in last["note"]
    ts = database.get_task_state(conv)
    assert ts["composer_workflow"]["page_name"] == "好宅日常"
    assert ts["requested_page"]["name"] == "好宅日常"          # a later press is checked against it
    assert ts["publish_hold"] is True                          # 「先不要發布」 still stands
    assert last["profile"]["publish_authorized"] is False
    assert turn_fakes["commit"] == 0 and turn_fakes["fill"] == 0


def test_under_a_carried_workflow_nothing_is_pressed_and_typing_waits_for_the_page(monkeypatch):
    with cw.active({"workflow": cw.WORKFLOW, "platform": "facebook", "kind": "page", "page_name": "好宅日常"}):
        assert safety.evaluate("browser_commit_action", {"target_ref": "b1"})["allow"] is False
        monkeypatch.setattr(cw, "identity_now", lambda page, els=None: {"status": "unknown", "other": []})
        v = safety.evaluate("browser_type", {"target_ref": "f1", "text": "端午節快樂"})
        assert v["allow"] is False and v["reason"] == "identity_unconfirmed"
        monkeypatch.setattr(cw, "identity_now", lambda page, els=None: {"status": "ok", "other": []})
        assert safety.evaluate("browser_type", {"target_ref": "f1", "text": "端午節快樂"}).get("allow") is not False


def test_an_explicit_publish_after_the_workflow_is_the_ordinary_publish_path(turn_fakes):
    conv = "cw-pub-" + uuid.uuid4().hex
    router.handle_chat(NAMED, conv)
    router.handle_chat("發布", conv)
    assert database.get_task_state(conv).get("composer_workflow") is None


# ---- 2. the tracker sees the page that comes back with an action ---------------------------
PAGE = {"title": "好宅日常 | Facebook", "url": "https://www.facebook.com/haozhai",
        "groups": {"primary_actions": [{"ref": "b1", "role": "button", "name": "載入更多"},
                                       {"ref": "b2", "role": "button", "name": "相片"}]}}


def test_page_after_is_a_look_at_the_screen():
    t = recovery.Tracker()
    t.acted("browser_click", {"target_ref": "b1"}, label="載入更多")
    assert t.observed("browser_snapshot", PAGE) == ""             # the page is now known
    assert t.before("browser_click", {"target_ref": "b1"}, label="載入更多") is None
    t.acted("browser_click", {"target_ref": "b1"}, label="載入更多")
    note = t.observed("browser_snapshot", PAGE)
    assert "和之前看過的一樣" in note                               # it led back here
    refused = t.before("browser_click", {"target_ref": "b1"}, label="載入更多")
    assert refused is not None and not refused["stop"]


def _browser_loop(monkeypatch, script, page_after):
    from app.tools import browser as browser_tools

    monkeypatch.setattr(browser_tools, "_TARGET_LABELS", {"b1": "載入更多", "f1": "建立貼文", **{f"r{i}": "載入更多" for i in range(1, 15)}})
    ran = []

    def run_tool(name, args, **kw):
        ran.append((name, dict(args or {})))
        # Pressed, and nothing on the page changed: executed, not verified (a click that
        # changed something is verified, and a straight retry of it is skipped as done).
        return results.ok("按了，頁面沒有變化", {"page_after": dict(page_after)}, executed=True,
                          verified=False)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    owner = "幫我在這個網頁一直按載入更多，把舊的貼文都打開"
    turn_context.set_owner_text(owner)
    try:
        res = loop.run_tool_loop(ScriptedProvider(script), owner, conversation_id="circle-web-" + uuid.uuid4().hex)
    finally:
        turn_context.set_owner_text("")
    return res, ran


def _click(n):
    return ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": "b1"}, f"c{n}")])


def test_in_the_loop_the_same_click_on_the_same_page_is_caught_through_page_after(monkeypatch):
    script = [_click(1), _click(2), _click(3), _click(4), ProviderResponse(text="這句不應該被要求產生")]
    res, ran = _browser_loop(monkeypatch, script, PAGE)
    assert [n for n, _ in ran].count("browser_click") == 2         # the 3rd was refused, the 4th stopped
    assert res["status"] == progress.PARTIAL and "任務還沒有完成" in res["friendly_message"]
    steps = res.get("steps") or []
    assert any(s.get("error_type") == "same_action_on_the_same_screen" for s in steps)


def test_the_same_button_under_a_new_ref_each_read_is_still_the_same_action(monkeypatch):
    """A page read gives the button a new ref each time: the loop's same-arguments guard never
    saw a repeat, and 14 identical presses went out before the step limit (measured with the
    tracker not fed page_after). The tracker judges by the button's name on the same page."""
    script = [ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": f"r{i}"}, f"c{i}")])
              for i in range(1, 15)] + [ProviderResponse(text="這句不應該被要求產生")]
    res, ran = _browser_loop(monkeypatch, script, PAGE)
    assert [n for n, _ in ran].count("browser_click") == 2
    assert res["status"] == progress.PARTIAL


def test_typing_where_the_box_cannot_be_read_back_is_not_called_no_progress(monkeypatch):
    def type_(n):
        return ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "f1", "text": "端午節快樂"}, f"t{n}")])

    res, ran = _browser_loop(monkeypatch, [type_(1), ProviderResponse(text="打好了。")], PAGE)
    steps = res.get("steps") or []
    assert not any("和之前看過的一樣" in str(s.get("summary") or "") for s in steps)
