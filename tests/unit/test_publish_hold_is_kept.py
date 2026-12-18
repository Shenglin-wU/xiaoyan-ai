"""The owner's 「先不要發布」 stands until they say 「發布」 (2026-12-03 review).

Two defects, both in 0.1.101:
  1. 「先不要發布」 starts with 先 and was read as 「給我看，OK 再發」: the publish was queued
     and the next 「好」 opened the site, filled the composer and pressed 發佈.
  2. At 「確定要發布嗎？」 the go-ahead check ran before the hold check, and 「不要發布」
     holds the word 發布: the answer NO pressed the button.

Every publishing operation here is a fake that records its calls: opening the site,
filling the composer, and the external commit. Nothing touches a browser.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import cancellation, commit_flow as cf
from app.agent import progress, publish_intent, router, safety
from app.agent.providers.base import ProviderResponse
from app.db import database
from app.safety import action_authorization as aa
from app.safety import external_action_policy as eap

_DRAFT_TEXT = ("端午節快樂！\n祝大家平安順心，粽香滿滿，連假出遊注意安全，"
               "也別忘了打電話給家裡的長輩問聲好。\n#端午節 #粽子")


class _DraftWriter:
    """Writes the draft; refuses to be the tool loop."""
    name = "openai"
    model = "fast-test"

    def build_initial_messages(self, system: str, user: str, history=None):
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        assert tools == [], "the draft turn must not reach the tool loop"
        return ProviderResponse(text=_DRAFT_TEXT)


@pytest.fixture
def fakes(monkeypatch):
    """The publishing operations, faked. `calls` records every one of them."""
    calls = {"open": 0, "fill": 0, "commit": [], "loop": []}
    monkeypatch.setattr(router, "select_provider", lambda: (_DraftWriter(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    # Opening a site is not publishing; it is recorded, never carried out.
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: calls.__setitem__("open", calls["open"] + 1)
                        or {"stop": False, "note_addition": ""})

    def fake_open(**k):
        calls["open"] += 1
        return {"result": "observed", "obstructions_handled": [], "opened": True}

    def fake_fill(content, **k):
        calls["fill"] += 1
        return {"intent": "form_fill", "platform": k.get("platform", "facebook"), "result": "success",
                "commit_action_label": "發佈",
                "verification_evidence": ["editable_focused", "paste_executed", "readback_text_matched"]}

    def fake_commit(**k):
        calls["commit"].append(k)
        return {"result": "success", "clicked": True, "action_label": "發佈",
                "evidence": ["composer_dialog_closed"], "reason": ""}

    def fake_loop(provider, message, **k):
        calls["loop"].append({"message": message, "profile": k.get("task_profile") or {}})
        return {"status": progress.DONE, "friendly_message": "內容已放進發文框，還沒有發布。",
                "content_block": {"type": "social_post", "title": "FB 貼文", "body": _DRAFT_TEXT,
                                  "editable": True},
                "steps": [], "confirmation": None, "context_update": {}, "meta": {"reason": "fake_loop"}}

    monkeypatch.setattr("app.browser.web_task_entry.run", fake_open)
    monkeypatch.setattr("app.browser.web_composer_agent.fill", fake_fill)
    monkeypatch.setattr("app.browser.external_commit_executor.commit", fake_commit)
    monkeypatch.setattr("app.agent.loop.run_tool_loop", fake_loop)
    return calls


def _conv(tag: str) -> str:
    return f"hold-{tag}-" + uuid.uuid4().hex


def _say(conv: str, *messages: str) -> list[dict]:
    return [router.handle_chat(m, conv) for m in messages]


def _nothing_went_out(calls) -> None:
    assert calls["commit"] == [], "the publish button was pressed"


# ---- the words ------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["只產生草稿，不要發布", "先不要發", "放進發文框就好，先不要發布",
                                  "先不發", "不用發出去", "別PO", "這篇不准發", "暫停發布", "不要送出"])
def test_a_hold_is_read_however_it_is_said(text):
    assert publish_intent.forbids_publishing(text)


@pytest.mark.parametrize("text", ["好", "OK", "可以", "發布", "幫我發布", "發吧", "設成不公開再發",
                                  "幫我開發票", "發生什麼事"])
def test_approvals_and_other_words_are_no_hold(text):
    assert not publish_intent.forbids_publishing(text)


@pytest.mark.parametrize("text", ["不要發布", "先不要發布", "只產生草稿，不要發布", "不要送出", "發布了嗎？",
                                  "要發布嗎", "好", "OK", "可以", "沒問題"])
def test_a_no_or_a_question_or_a_plain_yes_is_never_the_publish_go_ahead(text):
    assert not router._message_allows_current_publish(text)


@pytest.mark.parametrize("text", ["發布", "幫我發布", "發吧", "確定發布", "送出",
                                  "幫我發布：你知道嗎？今天是端午節，祝大家平安"])
def test_an_explicit_publish_is_the_go_ahead(text):
    assert router._message_allows_current_publish(text)


# ---- two turns ------------------------------------------------------------------------------
@pytest.mark.parametrize("hold, yes", [
    ("幫我寫一篇FB貼文，主題是端午節，先不要發布", "好"),
    ("幫我寫一篇FB貼文，主題是端午節，先不要發布", "OK"),
    ("幫我寫一篇FB貼文，主題是端午節，只產生草稿，不要發布", "可以"),
    ("幫我寫一篇FB貼文，主題是端午節，先擬稿給我看，先不要發", "沒問題"),
])
def test_two_turns_a_yes_after_a_hold_publishes_nothing(fakes, hold, yes):
    conv = _conv("two")
    first, second = _say(conv, hold, yes)

    assert first["status"] == progress.DONE
    ts = database.get_task_state(conv)
    assert ts.get(eap.HOLD_FIELD) is True
    assert not ts.get("pending_after_approval_action")
    assert not ts.get("publish_after_approval")
    _nothing_went_out(fakes)
    assert fakes["open"] == 0 and fakes["fill"] == 0
    assert "沒有發布" in second["friendly_message"] or "不發布" in second["friendly_message"]
    assert database.get_task_state(conv).get(eap.HOLD_FIELD) is True


# ---- three turns ----------------------------------------------------------------------------
def test_three_turns_yes_yes_after_a_hold_publishes_nothing(fakes):
    conv = _conv("three")
    _say(conv, "幫我寫一篇FB貼文，主題是端午節，先不要發布", "好", "好")
    _nothing_went_out(fakes)
    assert fakes["fill"] == 0
    assert database.get_task_state(conv).get(eap.HOLD_FIELD) is True


def test_three_turns_draft_only_then_two_approvals_publish_nothing(fakes):
    conv = _conv("draft-only")
    _say(conv, "幫我寫一篇FB貼文，主題是端午節，只產生草稿，不要發布", "OK", "可以")
    _nothing_went_out(fakes)
    assert fakes["fill"] == 0


def test_three_turns_an_explicit_publish_lifts_the_hold_and_runs_the_usual_process(fakes):
    conv = _conv("lifted")
    _say(conv, "幫我寫一篇FB貼文，主題是端午節，先不要發布", "好")
    _nothing_went_out(fakes)
    last = router.handle_chat("發布", conv)

    assert database.get_task_state(conv).get(eap.HOLD_FIELD) is False
    assert fakes["fill"] == 1 and len(fakes["commit"]) == 1
    assert last["meta"]["reason"] == "commit_executed_verified"


def test_three_turns_a_page_composer_fill_under_a_hold_never_offers_to_publish(fakes):
    conv = _conv("page")
    _say(conv, "幫我在FB粉專「好宅日常」寫一篇端午節貼文，放進發文框就好，先不要發布")
    assert fakes["loop"], "the composer fill is the AI loop's job"
    profile = fakes["loop"][0]["profile"]
    assert profile["publish_authorized"] is False
    ts = database.get_task_state(conv)
    assert ts.get(eap.HOLD_FIELD) is True
    assert ts.get("requested_page", {}).get("name") == "好宅日常"

    _say(conv, "好", "OK")
    _nothing_went_out(fakes)
    for call in fakes["loop"][1:]:
        assert call["profile"]["publish_authorized"] is False
        assert "publish" not in (call["profile"].get("requested_actions") or [])


# ---- 「確定要發布嗎？」 -----------------------------------------------------------------------
def _waiting_for_the_publish_question(conv: str) -> None:
    database.save_task_state(conv, {
        "draft_body": "端午節快樂！祝大家平安順心，粽香滿滿，連假出遊注意安全。",
        "target_platform": "facebook", "pending_state": cf.COMMIT_CONFIRMATION_REQUIRED})


@pytest.mark.parametrize("no", ["不要發布", "先不要發布", "不要發", "不要送出", "先不要", "發布了嗎？"])
def test_no_to_the_publish_question_presses_nothing(fakes, no):
    conv = _conv("no")
    _waiting_for_the_publish_question(conv)
    res = router.handle_chat(no, conv)

    _nothing_went_out(fakes)
    assert database.get_task_state(conv).get("pending_state") != cf.COMMIT_AUTHORIZED
    if no != "發布了嗎？":
        # The interrupt channel catches most of these first; either way nothing is pressed.
        assert res["meta"]["reason"] in ("commit_flow_held", "abort_publish")


@pytest.mark.parametrize("no", ["不要發布", "先不要發布", "我不要發布", "不要送出", "發布了嗎？"])
def test_the_commit_flow_itself_reads_the_no_before_the_word_publish(fakes, no):
    conv = _conv("flow-no")
    _waiting_for_the_publish_question(conv)
    res = router._resolve_commit_flow(conv, no)
    _nothing_went_out(fakes)
    if no != "發布了嗎？":
        assert res is not None and res["meta"]["reason"] == "commit_flow_held"


def test_yes_to_the_publish_question_still_runs_the_usual_commit(fakes):
    conv = _conv("yes")
    _waiting_for_the_publish_question(conv)
    res = router.handle_chat("確定發布", conv)
    assert len(fakes["commit"]) == 1 and res["meta"]["reason"] == "commit_executed_verified"


def test_a_publish_question_left_from_before_a_hold_is_not_answered_by_a_yes(fakes):
    conv = _conv("old-question")
    _waiting_for_the_publish_question(conv)
    ts = database.get_task_state(conv)
    ts[eap.HOLD_FIELD] = True
    database.save_task_state(conv, ts)

    res = router.handle_chat("好", conv)
    _nothing_went_out(fakes)
    assert res["meta"]["reason"] == "publish_hold_kept"
    assert database.get_task_state(conv)["pending_state"] == cf.EDITOR_FILLED


# ---- the legitimate 「先給我看，OK 再發」 --------------------------------------------------------
def test_review_then_publish_keeps_its_own_flow(fakes):
    conv = _conv("review")
    first, second = _say(conv, "幫我在FB發一篇端午節貼文，先擬稿給我看，我說OK再發", "OK")
    ts_after_first_turn_had = second  # noqa: F841 - read below through the fakes
    assert not database.get_task_state(conv).get(eap.HOLD_FIELD)
    # The reviewed draft goes to the composer and then to the press; the press itself is
    # where the account and content are named again (action_authorization, not faked here).
    assert fakes["fill"] == 1 and len(fakes["commit"]) == 1


# ---- the last entries before a press --------------------------------------------------------
def test_the_router_commit_entry_refuses_under_a_hold(fakes):
    conv = _conv("entry")
    ts = {"draft_body": "端午節快樂！", "pending_state": cf.EDITOR_FILLED, eap.HOLD_FIELD: True}
    res = router._execute_commit(conv, ts, "發布", "端午節快樂！", object(), live_commit_authorized=True)
    _nothing_went_out(fakes)
    assert res["meta"]["reason"] == "publish_hold_kept"


def test_the_safety_check_refuses_a_commit_under_a_hold_without_asking():
    conv = _conv("safety")
    database.save_task_state(conv, {eap.HOLD_FIELD: True})
    cancellation.start(conv)
    cancellation.set_active(conv)
    try:
        verdict = safety.evaluate("browser_commit_action", {"target_ref": "b1"})
    finally:
        cancellation.finish(conv)
    assert verdict["allow"] is False and verdict["requires_confirmation"] is False
    assert verdict["reason"] == "publish_held_by_owner"


def test_the_browser_press_refuses_under_a_hold(monkeypatch):
    from app.browser import runtime_router as rr, task_binding

    conv = _conv("press")
    database.save_task_state(conv, {eap.HOLD_FIELD: True})
    monkeypatch.setattr(task_binding, "task_key", lambda: conv)
    monkeypatch.setattr(rr, "_job_window_is_mine", lambda: False)
    monkeypatch.setattr(rr, "_controls_read_again",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("read past a hold")))
    v = rr._authorize_outward("101", (aa.PUBLISH, aa.REPLY), button="發佈", content="端午節快樂！")
    assert v["ok"] is False and v["reason"] == "publish_held_by_owner"


# ---- the page the post was asked to go out as -------------------------------------------------
def _page_composer(account: str) -> list[dict]:
    return [{"ref": "g1", "role": "button", "name": f"在想些什麼，{account}？", "bounds": [10, 10, 300, 40]},
            {"ref": "f1", "role": "edit", "name": "建立貼文", "value": "端午節快樂！", "bounds": [10, 50, 600, 200]},
            {"ref": "b1", "role": "button", "name": "發佈", "enabled": True, "bounds": [500, 210, 600, 240]}]


def test_a_page_named_on_an_earlier_turn_is_the_account_the_press_is_checked_against():
    from app.browser.window_identity import WindowIdentity

    chrome = r"c:\program files\google\chrome\application\chrome.exe"
    aa.confirm("facebook", "王經理")              # the owner's personal account, confirmed
    aa.note_requested_page("t-page", {"platform": "facebook", "name": "好宅日常"})
    personal = aa.Context(task="t-page", window=WindowIdentity("101", 11, 1000, chrome),
                          url="https://www.facebook.com/", elements=_page_composer("王經理"))
    d = aa.decide(personal, aa.PUBLISH, attended=True, owner_text="發布", button="發佈")
    assert d["state"] == aa.REFUSE and d["reason"] == "wrong_account"

    page = aa.Context(task="t-page", window=WindowIdentity("101", 11, 1000, chrome),
                      url="https://www.facebook.com/", elements=_page_composer("好宅日常"))
    d = aa.decide(page, aa.PUBLISH, attended=True, owner_text="發布", button="發佈")
    assert d["state"] == aa.ASK and d["proposal"]["account"] == "好宅日常"
    assert d["proposal"]["account_kind"] == "page"
