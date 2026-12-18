"""The signed-in account named by its own profile's composer entry, read from the WHOLE page (2026-12-05).

The last zero-Gemini live check read the whole /me page: 9 headings, none of them level 1, so the
heading rule could name nobody (owner: stop working on heading levels). What a real Facebook
profile does show is the composer entry 「○○，在想些什麼？」 - read as a strong sign on a real
profile by the M9-C observation (test account, 2026-11-17) - but the account check looked for it
only in what was ON SCREEN. It is now looked for in the existing whole-page census, and taken only
when:

* it is a control that can be pressed whose whole name is the entry (the same words in a post,
  a comment or a heading count for nothing);
* every entry names one account and no control gives another posting identity (a Page, a switch);
* the task's own tab is on the account's own profile page;
* the title and the one main heading, where they name someone, name the same account;
* exactly one account is confirmed, and it is that one.

The pages are built as Chrome reports them through UIA and passed through the real
windows_uia_bridge.page_census / page_headings. Made-up names only; nothing on this computer is
opened or read, no model is called.
"""

from __future__ import annotations

import json

import pytest

from app.agent import loop, progress, safety, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.browser import runtime_router as rr, task_binding, work_window
from app.browser import windows_uia_bridge as bridge
from app.safety import action_authorization as aa
from app.social import identity, pages
from app.tools import registry, results, social
from tests.unit.test_profile_main_heading import _PAGE_HEADINGS, _Doc, _El, _heading, _Uia, _Vanished

APPROVED = "王小明"
OTHER = "陳大華"
_PAGE_CENSUS = bridge.page_census
_REAL_DISPATCH = registry.dispatch
OWN = "https://www.facebook.com/profile.php?id=1000"


class _WholeDoc(_Doc):
    """A page document that also answers the census's 「every element」 search."""

    def FindAll(self, scope, cond):
        if cond == (0, None):
            from tests.unit.test_profile_main_heading import _Found

            return _Found(list(self.elements))
        return super().FindAll(scope, cond)


def _button(name, *, top=150, rid=10, offscreen=False):
    return _El(50000, name, top=top, rid=rid, offscreen=offscreen)


def _furniture():
    return [_El(50005, "Facebook", rid=900), _El(50005, "你的個人檔案", rid=901), _El(50000, "編輯個人檔案", top=300, rid=902),
            _El(50005, "首頁", rid=903), _heading("簡介", 2, top=400, rid=904), _heading("精選", 2, top=450, rid=905)]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": APPROVED, "kind": "person"}])
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


def _page(monkeypatch, elements, *, address=OWN, work_tab=True, broken=False, on_screen=()):
    """The page in the task's own work tab: `elements` the whole page, `on_screen` what the
    visible read holds (nothing by default - the composer is below the fold)."""
    if work_tab:
        work_window._WINDOWS[task_binding.task_key()] = {"handle": "500", "tabs": ["t1"],
                                                         "how": work_window.OPENED_BY_TASK}
        monkeypatch.setattr(work_window, "_address", lambda handle: address)
    if broken:
        elements = list(elements) + [_Vanished(50000, "x", rid=999)]
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: _Uia(_WholeDoc(list(elements))))
    monkeypatch.setattr(bridge, "page_census", _PAGE_CENSUS)
    monkeypatch.setattr(bridge, "page_headings", _PAGE_HEADINGS)
    monkeypatch.setattr(rr, "page_census", lambda name=None: bridge.page_census("500", name=name))
    monkeypatch.setattr(rr, "page_headings", lambda: bridge.page_headings("500"))
    monkeypatch.setattr(rr, "page_controls", lambda: [{"role": "link", "name": n} for n in on_screen])


def _check(monkeypatch, *extra, title="Facebook", **kw):
    _page(monkeypatch, _furniture() + list(extra), **kw)
    check: dict = {}
    out = social._profile_account("facebook", {"ok": True, "title": title}, check)
    return out, check


# 1. off screen, still found
def test_a_composer_entry_off_screen_is_found_in_the_whole_page(monkeypatch):
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？", top=1900, offscreen=True))
    assert out["status"] == "ok" and check["basis"] == "profile_composer"
    assert check["composer_source"] == "whole_page" and check["census_complete"] is True
    assert check["composer_entries"] == 1 and check["composer_names"] == 1 and check["address_ok"] is True


# 2. the right name, both ways Facebook writes it; the title supports it
@pytest.mark.parametrize("entry", [f"{APPROVED}，在想些什麼？", f"在想些什麼，{APPROVED}？"])
def test_the_approved_name_in_the_composer_entry_is_recognised(monkeypatch, entry):
    out, check = _check(monkeypatch, _button(entry), title=f"(3) {APPROVED} | Facebook")
    assert out["status"] == "ok" and check["matches_approved"] is True
    assert check["supporting_title"] == "agrees" and check["supporting_heading"] == "none"


# 3. the same name in someone else's post is not the entry
@pytest.mark.parametrize("elsewhere", [
    _El(50020, f"{APPROVED}，在想些什麼？", top=900, rid=20),            # a post's text
    _El(50005, f"分享了{APPROVED}，在想些什麼？的貼文", top=950, rid=21),  # a link holding the words
    _heading(APPROVED, 3, top=1000, rid=22),                             # a post author's heading
    _El(50005, APPROVED, top=1050, rid=23),                              # a link with the name
])
def test_the_same_name_somewhere_else_on_the_page_confirms_nothing(monkeypatch, elsewhere):
    out, check = _check(monkeypatch, elsewhere)
    assert out["status"] != "ok" and check["composer_entries"] == 0
    out, check = _check(monkeypatch, elsewhere, _button(f"{OTHER}，在想些什麼？"))
    assert out["status"] == "mismatch" and check["reason"] == "different_account"


# 4. a Page posting identity is not the personal account
def test_a_page_identity_is_never_taken_as_the_personal_account(monkeypatch):
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), _button("以好宅日常身分", top=180, rid=11))
    assert out["status"] == "unknown" and check["reason"] == "posting_identity_differs"
    out, check = _check(monkeypatch, _button("好宅日常，在想些什麼？"))
    assert out["status"] == "mismatch"
    # the owner's own name as the identity on the page agrees - and, with the account's own profile
    # read, an account the owner only NAMED is offered once to be bound to it (2026-12-05) before
    # it counts; a name alone cannot tell two same-name accounts apart
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), _El(50004, f"以{APPROVED}的身分留言", rid=12))
    assert out["status"] == "seen" and check["posting_identities"] == 1
    assert check["reason"] == "confirmed_without_profile"


# 5. another name, two names, two confirmed accounts, the page saying someone else
def test_a_different_or_ambiguous_account_stops_safely(monkeypatch):
    out, check = _check(monkeypatch, _button(f"{OTHER}，在想些什麼？"))
    assert out["status"] == "mismatch" and check["matches_approved"] is False
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), _button(f"{OTHER}，在想些什麼？", rid=11))
    assert out["status"] == "unknown" and check["reason"] == "composer_names_differ"
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), title=f"{OTHER} | Facebook")
    assert out["status"] == "unknown" and check["reason"] == "composer_differs_from_page"
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), _heading(OTHER, 1, top=120, rid=30))
    assert out["status"] == "unknown" and check["supporting_heading"] == "differs"
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": APPROVED, "kind": "person"},
                                                    {"name": APPROVED, "kind": "person"}])
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"))
    assert out["status"] == "several_confirmed"                   # two confirmed with one name: no guess
    monkeypatch.setattr(aa, "confirmed", lambda p: [])
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"))
    assert out["status"] == "seen" and check["reason"] == "no_confirmed_account"


@pytest.mark.parametrize("address", ["https://www.facebook.com/login/?next=%2Fme", "https://www.facebook.com/",
                                     "https://www.facebook.com/checkpoint/1", "https://example.com/x", ""])
def test_only_the_own_profile_page_in_the_tasks_own_tab_counts(monkeypatch, address):
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), address=address)
    assert out["status"] == "unknown" and check["reason"] == "not_the_own_profile_page"
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), work_tab=False)
    assert out["status"] == "unknown" and check["reason"] == "not_the_own_profile_page"


# 6. no composer entry, or a page not read whole: nothing guessed from it
def test_without_a_composer_entry_nothing_is_guessed(monkeypatch):
    out, check = _check(monkeypatch, _button("在想些什麼？"))       # an entry that names nobody
    assert out["status"] == "unknown" and check["composer_entries"] == 0
    assert check["reason"] == "no_single_main_heading"              # the heading rule, unchanged, decided
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), broken=True)
    assert out["status"] == "unknown" and check["composer_source"] == "not_read_whole"


def test_the_check_says_why_in_states_and_counts_only(monkeypatch):
    _, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？"), title=f"{OTHER} | Facebook")
    dumped = json.dumps(check, ensure_ascii=False)
    assert APPROVED not in dumped and OTHER not in dumped
    assert set(check) <= set(social._CHECK_KEYS)


# 7. an account not confirmed never reaches the form
OWNER = ("自己打開我已經登入的 Facebook，先確認現在登入的帳號是不是「王小明」，一致的話打開建立粉絲專頁的表單，"
         "名稱填「測試小店」，類別選「軟體」，停在建立粉絲專頁之前。")
CHECK = ProviderResponse(tool_calls=[ToolCall("social_accounts", {"platform": "facebook", "action": "list"}, "c1")])
OPEN_FORM = ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": "https://www.facebook.com/pages/create/"}, "c2")])
TYPE_NAME = ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "page:0:1", "text": "測試小店"}, "c3")])


def _turn(monkeypatch, entry):
    turn_context.set_owner_text(OWNER)
    state = {"at": ""}

    def open_and_read(url, **kw):
        state["at"] = url
        title = "Facebook" if url.endswith("/me") else "粉絲專頁 | Facebook"
        return {"ok": True, "text": "x", "controls": [], "title": title}

    monkeypatch.setattr(pages, "open_and_read", open_and_read)
    monkeypatch.setattr(pages, "read_here", lambda **kw: {"ok": True, "text": "x", "controls": [], "title": "Facebook"})
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    _page(monkeypatch, _furniture() + [_button(entry)], on_screen=("你的個人檔案",))
    # inside the loop the task is keyed by the conversation: the same work tab for it
    monkeypatch.setattr(work_window, "of", lambda key=None: {"handle": "500", "tabs": ["t1"],
                                                               "how": work_window.OPENED_BY_TASK})
    ran: list[str] = []

    def dispatch(name, arguments=None, *a, **k):
        ran.append(name)
        if name == "social_accounts":
            return _REAL_DISPATCH(name, arguments, *a, **k)
        return results.ok("ok", {}, executed=True, verified=True)

    monkeypatch.setattr(registry, "dispatch", dispatch)
    res = loop.run_tool_loop(ScriptedProvider([CHECK, OPEN_FORM, TYPE_NAME, ProviderResponse(text="名稱填好了。")]),
                             OWNER, conversation_id="composer-account")
    return ran, res


def test_an_unconfirmed_account_never_enters_form_filling(monkeypatch):
    ran, res = _turn(monkeypatch, f"{OTHER}，在想些什麼？")
    assert ran == ["social_accounts"]
    assert res["status"] == progress.PARTIAL
    assert (res.get("context_update") or {}).get("account_unconfirmed") == "facebook"
    assert turn_context.account_check("facebook") == "mismatch"


def test_a_confirmed_account_lets_the_form_be_filled(monkeypatch):
    ran, _res = _turn(monkeypatch, f"{APPROVED}，在想些什麼？")
    assert ran == ["social_accounts", "browser_navigate", "browser_type"]
    assert turn_context.account_check("facebook") == "ok"


# 8. the work window and the guards are untouched by the check
def test_the_check_only_reads_and_leaves_the_work_window_and_guards_as_they_are(monkeypatch):
    acted: list = []
    monkeypatch.setattr(rr, "execute", lambda *a, **k: acted.append(a) or {"ok": False})
    _page(monkeypatch, _furniture() + [_button(f"{APPROVED}，在想些什麼？")])
    before = json.dumps(work_window._WINDOWS, sort_keys=True, default=str)
    out = social._profile_account("facebook", {"ok": True, "title": "Facebook"}, {})
    assert out["status"] == "ok" and acted == []
    assert json.dumps(work_window._WINDOWS, sort_keys=True, default=str) == before
    turn_context.set_owner_text(OWNER)                              # a new turn: no check yet
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "x"})["reason"] == "account_not_verified"
    assert safety.evaluate("browser_commit_action", {"target_ref": "p"})["reason"] == "account_not_verified"
