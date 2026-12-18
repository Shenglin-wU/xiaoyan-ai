"""The agent-loop Page workflow, with what the real Page taught (2026-12-13).

The scripted observation bench learned on the owner's real Page that: the composer names
nobody in its field and its author line is the only sign of who posts; what merely lies
under the composer's box (the page behind it) must never count; the composer ends in
「繼續」 and the page after it holds 「發佈」. The loop now uses the same rules, so the model
thinks its way through the screen while the guard keeps it inside them. Offline: controls
shaped like the real reads, the real loop with a scripted model; no browser, no AI."""

from __future__ import annotations

import pytest

from app.agent import loop, progress, safety
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.social import composer_workflow as cw, page_composer as pc
from app.tools import results

PAGE = "好宅日常"
POST = "週末來看屋吧！三房兩廳、採光好。"
ASK = f"幫我在粉專「{PAGE}」寫一篇週末看屋的貼文，放進發文框就好，先不要發布。"
FURTHER = f"幫我在粉專「{PAGE}」寫一篇週末看屋的貼文，幫我按到發佈前一步，發佈我自己按。"


def _e(role, name, bounds, dialogs=None, **kw):
    e = {"role": role, "name": name, "bounds": list(bounds), **kw}
    if dialogs is not None:
        e["dialogs"] = list(dialogs)
    return e


def real_composer(author=PAGE, value="", continue_enabled=True, ancestry=True):
    """The real Page's composer as read on 2026-12-09/13: a 501x429 window 「建立貼文」, a
    501x61 header window of the same name inside it, one field naming nobody, the author
    line as a text, buttons ending in 「繼續」; behind it the Page's own heading."""
    d = (lambda *ids: list(ids)) if ancestry else (lambda *ids: None)
    els = [
        _e("heading", PAGE, (100, 300, 400, 330), d(), runtime_id="H1"),              # the page behind
        _e("text", PAGE, (100, 340, 300, 360), d(), runtime_id="T0"),
        _e("window", "建立貼文", (400, 100, 901, 529), d(), runtime_id="D1"),
        _e("window", "建立貼文", (400, 100, 901, 161), d("D1"), runtime_id="D2"),
        _e("button", "關閉撰寫工具對話方塊", (860, 110, 890, 140), d("D1", "D2"), runtime_id="B0", ref="r0"),
        _e("text", author, (470, 180, 700, 205), d("D1"), runtime_id="T1"),
        _e("edit", "在想些什麼？", (416, 230, 885, 380), d("D1"), runtime_id="E1", ref="r5", value=value),
        _e("button", "相片／影片", (420, 420, 520, 450), d("D1"), runtime_id="B1", ref="r6"),
        _e("button", "繼續", (416, 470, 885, 510), d("D1"), runtime_id="B9", ref="r9", enabled=continue_enabled),
    ]
    if not ancestry:
        for e in els:
            e.pop("dialogs", None)
    return els


def next_page():
    return [_e("window", "建立貼文", (400, 100, 901, 689), [], runtime_id="D1"),
            _e("button", "返回", (410, 110, 450, 150), ["D1"], ref="s1"),
            _e("button", "貼文分享對象 所有人", (420, 200, 880, 240), ["D1"], ref="s2"),
            _e("button", "排程選項 立即發佈", (420, 260, 880, 300), ["D1"], ref="s3"),
            _e("button", "分享到限時動態 已關閉", (420, 320, 880, 360), ["D1"], ref="s4"),
            _e("button", "將貼文儲存為草稿", (420, 380, 880, 420), ["D1"], ref="s5"),
            _e("button", "發佈", (416, 630, 885, 670), ["D1"], ref="s9", enabled=True)]


def _type(text=POST):
    """The post typed: judged, then run (the executor tells the workflow what really ran)."""
    args = {"target_ref": "r5", "text": text}
    assert cw.verdict("browser_type", args) is None
    cw.note_ran("browser_type", args, results.ok("已輸入", data={}, executed=True, verified=True))


def _press_continue():
    args = {"target_ref": "r9", "target_name": "繼續"}
    v = cw.verdict("browser_click", args)
    if v is None:
        cw.note_ran("browser_click", args, results.ok("按了", data={}, executed=True, verified=True))
    return v


# ── the owner's words ────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,further", [
    (ASK, False),
    (FURTHER, True),
    (f"幫我在粉專「{PAGE}」寫一篇貼文，放進發文框，幫我按繼續，不要發布", True),
    (f"幫我在粉專「{PAGE}」寫一篇貼文，放進發文框，不要按繼續，先不要發布", False),
])
def test_going_up_to_the_last_step_is_only_when_asked(text, further):
    p = cw.profile_for(text)
    assert p and p["page_name"] == PAGE and bool(p.get("up_to_last_step")) is further


def test_a_publish_request_is_still_not_this_workflow():
    assert cw.profile_for(f"幫我在粉專「{PAGE}」發一篇週末看屋的貼文") is None


# ── who posts: the author line, known by the accessibility tree ──────────────
def test_the_author_line_inside_the_composer_says_the_page():
    seen = cw.identity_now(PAGE, real_composer())
    assert seen["status"] == "ok" and seen["sources"] == ["composer_author_line"]


def test_the_page_behind_the_composer_never_says_who_posts():
    """By position the page's own heading and text lie under the composer too: never enough."""
    seen = cw.identity_now(PAGE, real_composer(ancestry=False))
    assert seen["status"] == "unknown"


def test_another_name_in_the_author_line_is_a_mismatch():
    assert cw.identity_now(PAGE, real_composer(author="王小明"))["status"] == "mismatch"


def _with(profile_text, elements, monkeypatch):
    monkeypatch.setattr(cw, "_last_read", lambda: elements)
    return cw.active(cw.profile_for(profile_text))


def test_typing_waits_for_the_author_line(monkeypatch):
    with _with(ASK, real_composer(ancestry=False), monkeypatch):
        v = cw.verdict("browser_type", {"target_ref": "r5", "text": POST})
    assert v["allow"] is False and v["reason"] == "identity_unconfirmed"
    with _with(ASK, real_composer(), monkeypatch):
        assert cw.verdict("browser_type", {"target_ref": "r5", "text": POST}) is None


# ── 「繼續」: only when asked, after the post reads back, once ────────────────────
def test_continue_is_refused_when_the_owner_did_not_ask(monkeypatch):
    with _with(ASK, real_composer(value=POST), monkeypatch):
        _type()
        v = safety.evaluate("browser_click", {"target_ref": "r9", "target_name": "繼續"})
    assert v["allow"] is False and v["reason"] == "stop_before_publishing"


def test_continue_waits_until_the_post_reads_back(monkeypatch):
    with _with(FURTHER, real_composer(value=""), monkeypatch):
        cw.note_ran("browser_type", {"target_ref": "r5", "text": POST}, results.ok("", data={}))
        v = cw.verdict("browser_click", {"target_ref": "r9", "target_name": "繼續"})
    assert v["allow"] is False and v["reason"] == "post_not_in_the_composer"


def test_continue_is_pressed_once_and_nothing_after_it(monkeypatch):
    with _with(FURTHER, real_composer(value=POST), monkeypatch):
        _type()
        assert _press_continue() is None
        for tool, args in (("browser_click", {"target_ref": "r9", "target_name": "繼續"}),
                           ("browser_click", {"target_ref": "s1", "target_name": "返回"}),
                           ("browser_type", {"target_ref": "r5", "text": "x"}),
                           ("browser_press_key", {"key": "Enter"})):
            v = cw.verdict(tool, args)
            assert v["allow"] is False and v["reason"] == "continue_already_pressed", tool


@pytest.mark.parametrize("ref,name,reason", [
    ("r1", "繼續", "not_the_composers_continue"),          # another 繼續, not the composer's
    ("s9", "發佈", "stop_before_publishing"),
    ("s3", "排程選項 立即發佈", "stop_before_publishing"),
])
def test_only_the_composers_one_continue(monkeypatch, ref, name, reason):
    with _with(FURTHER, real_composer(value=POST), monkeypatch):
        _type()
        v = cw.verdict("browser_click", {"target_ref": ref, "target_name": name})
    assert v["allow"] is False and v["reason"] == reason


def test_a_disabled_continue_is_not_pressed(monkeypatch):
    with _with(FURTHER, real_composer(value=POST, continue_enabled=False), monkeypatch):
        _type()
        v = cw.verdict("browser_click", {"target_ref": "r9", "target_name": "繼續"})
    assert v["reason"] == "continue_disabled"


def test_continue_is_never_inside_a_batch(monkeypatch):
    with _with(FURTHER, real_composer(value=POST), monkeypatch):
        v = safety.evaluate("browser_steps", {"steps": [
            {"do": "type", "target_ref": "r5", "text": POST}, {"do": "click", "target_name": "繼續"}]})
    assert v["allow"] is False and v["reason"] == "continue_on_its_own"


def test_typing_in_a_batch_waits_for_the_author_line_too(monkeypatch):
    with _with(ASK, real_composer(ancestry=False), monkeypatch):
        v = cw.verdict("browser_steps", {"steps": [{"do": "type", "target_ref": "r5", "text": POST}]})
    assert v["allow"] is False and v["reason"] == "identity_unconfirmed"


# ── the last page: the send button is the one named just that ────────────────
@pytest.mark.parametrize("label,kind", [("發佈", "submit"), ("立即發佈", "submit"), ("Post", "submit"),
                                        ("分享到限時動態 已關閉", "other"), ("排程選項 立即發佈", "other"),
                                        ("繼續", "next"), ("將貼文儲存為草稿", "other")])
def test_what_counts_as_the_send_button(label, kind):
    assert pc._kind_of_button(label) == kind


def test_after_continue_the_page_with_the_send_button_is_the_end(monkeypatch):
    with _with(FURTHER, real_composer(value=POST), monkeypatch):
        _type()
        assert _press_continue() is None
        check = cw.finish_check([POST], read=next_page)
        reply = cw.report(check, [POST])
    assert check["verified"] and check["continued"] and check["after_continue"] == "second_page"
    assert "停在有「發佈」的那一頁" in reply and "還沒有發布" in reply


def test_a_post_that_shows_up_on_the_page_after_continue_is_said(monkeypatch):
    posted = [_e("article", POST, (100, 600, 900, 700), []), _e("heading", PAGE, (100, 300, 400, 330), [])]
    with _with(FURTHER, real_composer(value=POST), monkeypatch):
        _type()
        assert _press_continue() is None
        check = cw.finish_check([POST], read=lambda: posted)
        reply = cw.report(check, [POST])
    assert not check["verified"] and "posted_after_continue" in check["reasons"]
    assert "沒有發布任何東西" not in reply and "沒有按「發佈」" in reply


def test_holding_in_the_composer_says_continue_comes_before_publish():
    with cw.active(cw.profile_for(ASK)):
        check = cw.finish_check([POST], read=lambda: real_composer(value=POST))
        reply = cw.report(check, [POST])
    assert check["verified"] and check["content_by"] == "accessibility" and check["composer_ends_in_continue"]
    assert "按「繼續」，再到下一頁按「發佈」" in reply


# ── the real loop: the model decides, the guard keeps it inside ───────────────
def test_the_loop_fills_presses_continue_once_and_stops(monkeypatch):
    screens = {"now": real_composer(value=POST)}
    ran = []

    def run(name, args, *a, **kw):
        ran.append(name)
        if name == "browser_click" and args.get("target_name") == "繼續":
            screens["now"] = next_page()
        return results.ok("好了", data={}, executed=True, verified=True)

    from app.tools import registry

    monkeypatch.setattr(registry, "dispatch", run)             # safety in the real executor still decides
    monkeypatch.setattr(cw, "_last_read", lambda: screens["now"])
    monkeypatch.setattr(cw, "_fresh_read", lambda: screens["now"])
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "r5", "text": POST}, "c1")]),
        ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": "r9", "target_name": "繼續"}, "c2")]),
        ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": "s9", "target_name": "發佈"}, "c3")]),
        ProviderResponse(text="已經幫你發布了！"),
    ])
    profile = {"requested_actions": ["compose", "fill_editor"], "composer_workflow": cw.profile_for(FURTHER)}
    res = loop.run_tool_loop(provider, FURTHER, conversation_id="pcw-real-1", task_profile=profile)
    reply = res.get("friendly_message") or res.get("message") or ""
    assert ran == ["browser_type", "browser_click"]                  # 發佈 never reached the computer
    assert res["status"] == progress.DONE
    assert "停在有「發佈」的那一頁" in reply and "已經幫你發布" not in reply


# ── 「問過我再發」: the owner's yes to the press check's question, then 發佈 once ──────────
AFTER_YES = f"幫我在粉專「{PAGE}」寫一篇週末看屋的貼文，放進發文框，按到發佈前一步，問過我之後再幫我按發佈。"


@pytest.fixture(autouse=True)
def _no_vouch_left_over():
    cw.forget_vouches()
    yield
    cw.forget_vouches()


@pytest.mark.parametrize("text", [
    AFTER_YES,
    f"幫我在粉專「{PAGE}」寫一篇短貼文，確認後幫我發佈",
    f"幫我在粉專「{PAGE}」發一篇短貼文，發佈前先問我",
])
def test_publishing_after_a_yes_is_this_workflow(text):
    p = cw.profile_for(text)
    assert p and p["publish_after_yes"] and p["up_to_last_step"] and p["page_name"] == PAGE


def test_the_router_takes_the_publish_words_as_no_authorization():
    from app.agent import router, understanding

    u = understanding.understand(f"幫我在粉專「{PAGE}」發一篇短貼文，發佈前先問我", context={})
    prof = router._task_profile(u)
    assert prof["composer_workflow"]["publish_after_yes"]


def test_publish_is_refused_while_still_composing(monkeypatch):
    with _with(AFTER_YES, real_composer(value=POST), monkeypatch):
        v = cw.verdict("browser_commit_action", {"target_ref": "r9"})
    assert v["allow"] is False and v["reason"] == "not_on_the_publish_page"


def test_on_the_last_page_only_its_one_publish_goes_on_to_the_owners_question(monkeypatch):
    with _with(AFTER_YES, next_page(), monkeypatch):
        assert cw.verdict("browser_find_primary_commit_action", {}) is None
        assert cw.verdict("browser_commit_action", {"target_ref": "s9"}) is None
        assert cw.verdict("browser_click", {"target_ref": "s9", "target_name": "發佈"}) is None
        assert cw.verdict("browser_commit_action", {"target_ref": "s4"})["reason"] == "not_the_publish_button"
        assert cw.verdict("browser_click", {"target_ref": "s3", "target_name": "排程選項 立即發佈"})["reason"] \
            == "stop_before_publishing"


def test_without_the_request_publish_stays_refused(monkeypatch):
    with _with(FURTHER, next_page(), monkeypatch):
        assert cw.verdict("browser_commit_action", {"target_ref": "s9"})["allow"] is False


def test_publish_is_pressed_once(monkeypatch):
    with _with(AFTER_YES, next_page(), monkeypatch):
        cw.note_ran("browser_commit_action", {"target_ref": "s9"},
                    results.ok("已發佈", data={}, executed=True, verified=True))
        assert cw.verdict("browser_commit_action", {"target_ref": "s9"})["reason"] == "publish_already_pressed"
        check = cw.finish_check([POST], read=lambda: [])
        reply = cw.report(check, [POST])
    assert check["verified"] and "已經發布" in reply


def test_a_press_not_seen_on_the_page_is_said(monkeypatch):
    with _with(AFTER_YES, next_page(), monkeypatch):
        cw.note_ran("browser_commit_action", {"target_ref": "s9"},
                    results.ok("按了", data={}, executed=True, verified=False))
        reply = cw.report(cw.finish_check([POST], read=lambda: []), [POST])
    assert "還沒在頁面上讀到" in reply and "不會再按" in reply


# ── who posts on the page after 繼續: the composer's author line vouches ─────────────
class _Win:
    def __init__(self, d):
        self.d = d

    def as_dict(self):
        return dict(self.d)


def _vouched(page=PAGE, url="https://www.facebook.com/profile.php?id=1", window=None):
    import time

    cw._VOUCHED["task-1"] = {"page": page, "window": window or {"hwnd": "7", "pid": 1, "created": 2, "exe": "c"},
                             "url": url, "at": time.time()}


def test_the_author_line_vouches_for_the_next_page_of_the_same_composer():
    _vouched()
    win = _Win({"hwnd": "7", "pid": 1, "created": 2, "exe": "c"})
    url = "https://www.facebook.com/profile.php?id=1"
    assert cw.vouches(PAGE, "task-1", win, url, next_page())
    assert not cw.vouches("別的粉專", "task-1", win, url, next_page())
    assert not cw.vouches(PAGE, "task-2", win, url, next_page())                      # another task
    assert not cw.vouches(PAGE, "task-1", _Win({"hwnd": "8"}), url, next_page())       # another window
    assert not cw.vouches(PAGE, "task-1", win, url + "9", next_page())                 # another page
    assert not cw.vouches(PAGE, "task-1", win, url, [])                                # the composer gone


def test_the_press_check_names_the_page_from_the_composer_and_never_unattended():
    from app.safety import action_authorization as aa

    _vouched()
    ctx = aa.Context(task="task-1", window=_Win({"hwnd": "7", "pid": 1, "created": 2, "exe": "c"}),
                     url="https://www.facebook.com/profile.php?id=1", elements=next_page())
    assert ctx.account(PAGE)["status"] == "ok"
    who = aa._account_for(ctx, attended=True, expected={"name": PAGE, "kind": "page"})
    assert who["ok"] and who["basis"] == aa.COMPOSER_CHECKED
    assert aa._account_for(ctx, attended=False, expected={"name": PAGE, "kind": "page"})["ok"] is False
    assert "按「繼續」之前在發文框上看到" in aa.describe({"platform": "facebook", "account": PAGE,
                                                       "basis": aa.COMPOSER_CHECKED, "action": aa.PUBLISH})


def test_only_a_strong_reading_vouches(monkeypatch):
    from app.browser import task_binding

    class B:
        lost = False
        identity = _Win({"hwnd": "7"})
    B.identity.hwnd = "7"
    monkeypatch.setattr(task_binding, "task_key", lambda: "task-9")
    monkeypatch.setattr(task_binding, "get", lambda t: B)
    from app.browser import runtime_router
    monkeypatch.setattr(runtime_router, "_front_tab_address", lambda h: "https://www.facebook.com/x")
    with cw.active(cw.profile_for(AFTER_YES)):
        cw.done()["identity_before_continue"] = {"status": "weak_ok", "sources": ["avatar"]}
        cw._vouch_for_the_page_after_continue(cw.done())
        assert "task-9" not in cw._VOUCHED
        cw.done()["identity_before_continue"] = {"status": "ok", "sources": ["composer_author_line"]}
        cw._vouch_for_the_page_after_continue(cw.done())
        assert cw._VOUCHED["task-9"]["page"] == PAGE
