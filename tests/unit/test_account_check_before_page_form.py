"""A Page is made only after THIS turn saw the signed-in account confirmed (2026-12-05, offline).

The second fill-only live run: social_accounts said 「unknown」 on the account's own profile
page, and the model went on - it opened the creation form, tried to type the Page name, and
asked to record the name it had been told to CHECK as the owner's account. Only the live
test's own fence stopped the typing. Now the product itself:

* a Page-making turn fills in and presses nothing until its own account check said ok
  (app/agent/safety._account_not_verified, every acting tool, browser_steps too);
* a check that did not say ok ENDS that turn in the loop - no further step, no further model
  round, outcome account_unconfirmed (app/agent/loop._note_account_check);
* the name the owner asked to check is not recorded as their account;
* the account check says why it failed, in states and counts (app/tools/social);
* a page heading reaches the account check at all: Chrome reports a heading as UIA TEXT with
  ARIA role heading, and no element of a real read ever carried the role 「heading」.

Made-up names and pages; nothing on this computer is opened or read, no model is called.
"""

from __future__ import annotations

import json

import pytest

from app.agent import executor, loop, progress, safety, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.social import identity, pages
from app.tools import registry, results, social

OWNER = ("自己打開我已經登入的 Facebook，先確認現在登入的帳號是不是「王小明」，一致的話打開建立粉絲專頁的表單，"
         "名稱填「測試小店」，類別選「軟體」，停在建立粉絲專頁之前。")
_REAL_DISPATCH = registry.dispatch


@pytest.fixture(autouse=True)
def _turn():
    turn_context.set_owner_text(OWNER)
    yield
    turn_context.set_owner_text("")


def _facebook(monkeypatch, *, title="王小明 | Facebook", headings=("王小明",), confirmed=("王小明",),
              list_first_read="ok"):
    """Stand-ins for the pages social_accounts reads (the real tool code runs)."""
    from app.browser import runtime_router
    from app.safety import action_authorization as aa

    state = {"at": "", "list_reads": 0}

    def open_and_read(url, **kw):
        state["at"] = url
        if url.endswith("/me"):
            return {"ok": True, "text": "x", "controls": [], "title": title, "url": "https://www.facebook.com/x"}
        state["list_reads"] += 1
        if list_first_read == "no_text":
            return {"ok": False, "reason": "no_page_text"}
        return {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "粉絲專頁 | Facebook"}

    def read_here(**kw):
        if state["at"].endswith("/me"):
            return {"ok": True, "text": "x", "controls": [], "title": title, "url": "https://www.facebook.com/x"}
        state["list_reads"] += 1
        return {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "粉絲專頁 | Facebook"}

    monkeypatch.setattr(pages, "open_and_read", open_and_read)
    monkeypatch.setattr(pages, "read_here", read_here)
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(runtime_router, "page_controls", lambda: (
        [{"role": "heading", "name": h} for h in headings] if state["at"].endswith("/me")
        else [{"role": "link", "name": "你的個人檔案"}]))
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": n, "kind": "person"} for n in confirmed])
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    return state


def _dispatch(monkeypatch):
    ran: list[str] = []

    def dispatch(name, arguments=None, *a, **k):
        ran.append(name)
        if name == "social_accounts":
            return _REAL_DISPATCH(name, arguments, *a, **k)
        return results.ok("ok", {}, executed=True, verified=True)

    monkeypatch.setattr(registry, "dispatch", dispatch)
    return ran


def _run(responses):
    return loop.run_tool_loop(ScriptedProvider(responses), OWNER, conversation_id="page-form-account")


CHECK = ProviderResponse(tool_calls=[ToolCall("social_accounts", {"platform": "facebook", "action": "list"}, "c1")])
OPEN_FORM = ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": "https://www.facebook.com/pages/create/"}, "c2")])
TYPE_NAME = ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "page:0:1", "text": "測試小店"}, "c3")])


# 1. confirmed on the screen → the form may be filled
def test_with_the_account_confirmed_the_form_is_filled(monkeypatch):
    _facebook(monkeypatch)
    ran = _dispatch(monkeypatch)
    res = _run([CHECK, OPEN_FORM, TYPE_NAME, ProviderResponse(text="名稱填好了。")])
    assert ran == ["social_accounts", "browser_navigate", "browser_type"]
    assert turn_context.account_check("facebook") == "ok"
    assert not (res.get("context_update") or {}).get("account_stop")


# 2. unknown → nothing is opened or typed after the check, and the turn ends there
@pytest.mark.parametrize("kw", [dict(headings=()), dict(title="Facebook"), dict(headings=("陳大華",)),
                                dict(confirmed=("王小明", "李大同")), dict(title="陳大華 | Facebook",
                                                                         headings=("陳大華",))])
def test_an_account_not_confirmed_ends_the_turn_before_the_form(monkeypatch, kw):
    _facebook(monkeypatch, **kw)
    ran = _dispatch(monkeypatch)
    res = _run([CHECK, OPEN_FORM, TYPE_NAME, ProviderResponse(text="已填好。")])
    assert ran == ["social_accounts"]                       # no form opened, no typing, no model round
    assert res["status"] == progress.PARTIAL
    assert (res.get("context_update") or {}).get("account_unconfirmed") == "facebook"
    assert "沒有打開建立表單" in res["friendly_message"]
    assert turn_context.account_check("facebook") != "ok"


# 3. the name the owner asked to CHECK is not recorded as theirs
def test_the_name_to_check_is_never_recorded_as_the_owners_account():
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": "王小明"})
    assert not v["allow"] and v["reason"] == "account_named_for_checking"
    turn_context.set_owner_text("我的 Facebook 帳號是王小明，幫我建立一個粉絲專頁")
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": "王小明"})
    assert v["allow"] and v["requires_confirmation"]       # stated by the owner: asked, as before
    turn_context.set_owner_text("幫我查明天天氣")             # nothing to do with making a Page
    assert safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm",
                                               "name": "王小明"})["reason"] == "confirm_account"


# 4. a page not drawn yet is read once more - and is never taken as confirmed
def test_a_profile_still_drawing_is_read_again_and_not_taken_as_confirmed(monkeypatch):
    _facebook(monkeypatch, title="Facebook", headings=())
    out = social._accounts({"platform": "facebook"})
    check = out.data["account"]["check"]
    assert out.data["account"]["status"] == "unknown" and check["read_again"] is True
    assert check["reason"] == "no_headings" and check["final_status"] == "unknown"
    assert turn_context.account_check("facebook") == "unknown"


def test_the_pages_list_read_too_early_is_read_once_more_in_the_same_tab(monkeypatch):
    state = _facebook(monkeypatch, list_first_read="no_text")
    out = social._accounts({"platform": "facebook"})
    assert state["list_reads"] == 2 and out.data["account"]["status"] == "ok"


def test_the_check_says_why_in_states_and_counts_only(monkeypatch):
    _facebook(monkeypatch, headings=("陳大華", "動態消息"))
    out = social._accounts({"platform": "facebook"})
    check = out.data["account"]["check"]
    assert check == {"pages_read_ok": True, "profile_opened": True, "page_loaded": True, "title_read": True,
                     "title_name_found": True, "headings": 2, "headings_usable": 1,
                     "heading_matches_title": False, "headings_with_level": 0, "main_headings": 0,
                     "headings_source": "on_screen", "headings_offscreen": 0,
                     "composer_source": "not_read_whole", "census_complete": False, "composer_entries": 0,
                     "composer_names": 0, "posting_identities": 0,
                     "me_address": "no_work_window", "me_address_names_one_account": False,
                     "identity_control_roles": {}, "identity_control_uses": {}, "identity_controls_whole_name": 0,
                     "identity_controls_offer_switch": 0, "identity_control_names": 0,
                     "identity_controls_match_approved": 0, "bare_composer_entries": 0, "switch_controls": 0,
                     "profile_match": "not_used",
                     "reason": "heading_differs_from_title",
                     "final_status": "unknown"}
    assert "王小明" not in json.dumps(check, ensure_ascii=False)
    assert "陳大華" not in json.dumps(check, ensure_ascii=False)
    _facebook(monkeypatch)
    assert social._accounts({"platform": "facebook"}).data["account"]["check"]["matches_approved"] is True


# 5. whatever the model tries, the formal program refuses or ends it
@pytest.mark.parametrize("tool, args", [
    ("browser_type", {"target_ref": "page:0:1", "text": "測試小店"}),
    ("browser_select_option", {"target_ref": "page:0:2", "option": "軟體"}),
    ("browser_steps", {"steps": [{"do": "type", "ref": "page:0:1", "text": "測試小店"}]}),
    ("browser_click", {"target_ref": "page:0:3"}),
    ("browser_commit_action", {"target_ref": "page:0:4"}),
])
def test_before_any_check_nothing_is_filled_or_pressed(tool, args):
    v = safety.evaluate(tool, args)
    assert not v["allow"] and v["reason"] == "account_not_verified"


def test_the_model_trying_to_type_first_is_refused_in_the_loop(monkeypatch):
    _facebook(monkeypatch)
    ran = _dispatch(monkeypatch)
    res = _run([TYPE_NAME, ProviderResponse(text="沒辦法填。")])
    assert ran == []
    assert res["steps"][0]["error_type"] == "blocked_by_safety" and res["steps"][0]["reason"] == "account_not_verified"


def test_a_check_from_an_earlier_turn_does_not_count():
    turn_context.note_account_check("facebook", "ok")
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "x"})["allow"]
    turn_context.set_owner_text(OWNER)                       # a new turn of the same request
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "x"})["reason"] == "account_not_verified"


def test_turns_that_make_no_page_are_not_held_by_the_account_rule():
    turn_context.set_owner_text("幫我在這個表單填上我的名字")
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "王小明"}).get("reason") != "account_not_verified"


# the heading the check needs is there in a real read
class _El:
    def __init__(self, ct, name, aria):
        self.CurrentControlType, self.CurrentName, self.aria = ct, name, aria
        self.CurrentBoundingRectangle = type("R", (), {"left": 0, "top": 0, "right": 10, "bottom": 10})()
        self.CurrentIsOffscreen, self.CurrentIsEnabled = False, True
        self.CurrentAutomationId, self.CurrentHasKeyboardFocus, self.CurrentIsKeyboardFocusable = "", False, False

    def GetCurrentPropertyValue(self, _prop):
        return self.aria

    def GetRuntimeId(self):
        return (1, 2, 3)


def test_a_heading_reported_as_text_with_aria_role_heading_is_a_heading():
    from app.browser import windows_uia_bridge as bridge

    assert bridge._node(_El(50020, "王小明", "heading"), "r")["role"] == "heading"
    assert bridge._node(_El(50020, "王小明", ""), "r")["role"] == "text"
    assert bridge._node(_El(50000, "建立", "heading"), "r")["role"] == "button"
