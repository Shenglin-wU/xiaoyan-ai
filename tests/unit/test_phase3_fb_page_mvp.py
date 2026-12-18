"""Phase 3, first product goal, offline (2026-12-09): 「每天幫我的 Facebook 粉絲專頁準備並發布
一篇文章」 - said once, authorised once, then carried out on schedule through the visible
screen, verified, recorded and reported.

Ten different tasks are run through the PRODUCT's own code: the sentence reader and the one
authorisation question (app/assignments/intent, commands), the scheduling engine and its
drafts (engine, store), planning / writing / checking (app/social planner, the simulated
writer, content_check), the permissions, the visible publisher's decisions on every look
(app/social/visible_publisher), the wall detectors (obstruction_detector,
account_challenge), the account pause (account_guard), the run ledger and the notices.

What is a STAND-IN here, and only here:
  * the screen - Chrome, Windows UI Automation and the local mock Facebook Page - is
    `FbPage`, which answers the browser tools as that page does (no window is opened, no
    key or click is sent; tests/conftest.py refuses both);
  * the job window, the hit test, the file dialog, screenshots and OCR;
  * the clock (the engine is ticked at chosen times) and 「a new process」 after a crash;
  * the AI: the product's own simulated writer (no model is asked, nothing is spent).
Nothing here says a real platform works. With XIAOYAN_PHASE3_RECORD set, the ten results
are written there as JSON."""

from __future__ import annotations

import contextlib
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

from app.assignments import commands, engine, permissions, store
from app.runtime import ai_budget, notifications, run_ledger
from app.social import account_guard, visible_publisher as vp
from app.social import assignment as social_assignment
from app.tools import results
from tests.unit import test_visible_publisher as base

URL = "http://127.0.0.1:9/d/fb-page"
OWNER = "王小明（虛構個人檔案）"
RECORD: list[dict] = []
WALLS = ("login", "verification")


class FbPage(base.Screen):
    """The local mock Facebook Page. Sign-in and verification pages are given as the controls
    and words such a page has; WHAT they are is decided by the product's own detectors, the
    way the snapshot tool decides it."""

    def __init__(self, page: str, **kw):
        kw.setdefault("identity", page)
        kw.setdefault("offered", (OWNER, page))
        super().__init__(flow="facebook", **kw)
        self.page = page

    def _wall(self) -> list[dict]:
        box = lambda ref, role, name, **more: {"ref": ref, "role": role, "name": name,  # noqa: E731
                                               "bounds": [100, 100, 400, 130], **more}
        if self.condition == "login":
            return [box("w1", "edit", "電子郵件地址或手機號碼"), box("w2", "edit", "密碼", password=True),
                    box("w3", "button", "登入"), box("w4", "link", "忘記密碼？"), box("w5", "button", "建立新帳號")]
        return [box("w1", "edit", "輸入 6 位數驗證碼"), box("w2", "button", "繼續"),
                box("w3", "link", "重新傳送驗證碼")]

    def _page(self) -> str:
        if self.condition == "verification":
            return ("檢查你的手機 為了保護你的帳號，我們已傳送 6 位數驗證碼到你的手機號碼 ●●●● 88。"
                    "請輸入驗證碼以繼續。 沒有收到？重新傳送驗證碼")
        return super()._page()

    def dispatch(self, name, args=None):
        if name == "browser_snapshot" and self.condition in WALLS:
            from app.browser import account_challenge, obstruction_detector

            self.calls.append(name)
            els = self._wall()
            found = obstruction_detector.detect([{"label": e["name"], "role": e["role"]} for e in els])
            obstruction = ({k: found.get(k) for k in ("obstructions", "blocking", "needs_user_attention", "reason")}
                           if found.get("present") else None)
            challenge = account_challenge.detect(url=URL, text=self._page(), elements=els)
            if challenge.get("challenge") or (obstruction or {}).get("reason") == "two_factor_required":
                obstruction = {**(obstruction or {}), "reason": "security_challenge", "blocking": True,
                               "needs_user_attention": True, "next": "stop_and_tell_the_owner"}
            return results.ok("", {"revision": 1, "groups": {"all": els}, "obstruction": obstruction})
        return super().dispatch(name, args)


@pytest.fixture()
def desk(monkeypatch):
    """The stand-ins, in one place. Everything else is the product."""
    from app.browser import job_window, runtime_router
    from app.tools import registry

    holder: dict = {}
    notifications.clear()                      # each task starts with nothing told
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    monkeypatch.setattr(registry, "dispatch", lambda name, args=None: holder["screen"].dispatch(name, args))
    monkeypatch.setattr(runtime_router, "page_controls", lambda: [])
    monkeypatch.setattr(vp, "_wait_for_file_dialog", lambda timeout_s=6.0: None)
    monkeypatch.setattr(vp, "_close_leftover_file_dialog", lambda: None)
    monkeypatch.setattr(vp.time, "sleep", lambda s_: None)
    monkeypatch.setattr(vp, "_read_screen_pixels", lambda picture, words: {"ran": False})
    monkeypatch.setattr(vp._Run, "_alive", lambda self: True)
    monkeypatch.setattr(vp._Run, "_ours", lambda self: True)
    monkeypatch.setattr(vp._Run, "screen", lambda self, name: "")
    monkeypatch.setattr(social_assignment, "_TEST_HOOKS", {})

    @contextlib.contextmanager
    def window(**kw):
        holder.setdefault("windows", []).append(kw.get("profile_dir"))
        yield {"ok": True, "handle": "1"}

    monkeypatch.setattr(job_window, "window", window)
    return holder


def _monday():
    day = engine.now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    return day + timedelta(days=(7 - day.weekday()) % 7 or 7)


def _at(day, hour, minute=0):
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _set_up(desk, sentence: str, page: str, screen: FbPage, *, first: str = "") -> dict:
    """The owner's words, the one question, the yes. Then - test set-up, not the product -
    the Page is tied to the local mock page and the assignment is dated to the day before."""
    said: list[dict] = []
    if first:
        asked = commands.say(first)
        said.append({"owner": first, "xiaoyan": asked["message"], "saved": bool(asked.get("assignment"))})
        assert asked.get("needs_details") and not store.all_assignments()
    question = commands.say(sentence)
    said.append({"owner": sentence, "xiaoyan": question["message"], "saved": bool(question.get("assignment"))})
    assert question.get("needs_confirmation") and not store.all_assignments(), question
    done = commands.say(sentence, confirm=True)
    said.append({"owner": "（回答：好）", "xiaoyan": done["message"], "saved": True})
    a = done["assignment"]
    assert done.get("authorized") and permissions.auto_publish_allowed(a["id"], "")
    start = _at(_monday(), 7)                      # handed over on the first day, before its post is due
    store.update(a["id"], spec={**a["spec"], "publisher": "visible",
                                "destination": {**a["spec"]["destination"], "entry_url": URL}},
                 created_at=start.timestamp(), resumed_at=start.timestamp())
    desk["screen"] = screen
    return {"assignment": store.get(a["id"]), "said": said, "sim_before": ai_budget.summary()["simulated"]["requests"],
            "real_before": ai_budget.summary()["spent"]}


def _notices(page: str) -> list[dict]:
    rows = notifications.list_notifications(limit=200)
    rows = rows.get("notifications") if isinstance(rows, dict) else rows
    return [{"kind": r.get("kind"), "title": r.get("title"), "body": (r.get("body") or "")[:160]}
            for r in sorted(rows or [], key=lambda r: r.get("id") or 0) if page in str(r.get("title") or "")]


def _result(n: int, task: str, ctx: dict, screen: FbPage, *, expect: str, slots: list, stopped_ok=None,
            human: list[str] | None = None, note: str = "") -> dict:
    a = store.get(ctx["assignment"]["id"])
    drafts = [store.draft_for(a["id"], s.isoformat()) for s in slots]
    drafts = [d for d in drafts if d]
    texts = [str(d.get("text") or "") for d in drafts]
    on_page = [sum(1 for p in screen.posts if p == t) for t in texts]
    published = [d for d in drafts if d["status"] == engine.DONE]
    notices = _notices(a["title"])
    titles = [x["title"] for x in notices]
    last = drafts[-1] if drafts else {}
    identity = ((last.get("screen") or {}).get("identity") or {})
    switches = sum(int(((d.get("screen") or {}).get("identity") or {}).get("switch_attempts") or 0) for d in drafts)
    paused = account_guard.paused("facebook") or {}
    out = {
        "n": n, "task": task, "page": a["title"], "expected": expect,
        "set_up": ctx["said"],
        "drafts": [{"slot": d["slot"][:16], "status": d["status"], "reason": (d.get("hold_reason") or d.get("result") or "")[:160],
                    "stage": (d.get("screen") or {}).get("stage", ""), "steps": (d.get("screen") or {}).get("steps", 0)}
                   for d in drafts],
        "published": len(published), "posts_on_the_page": len(screen.posts),
        "each_post_on_the_page_once": bool(published) and all(c == 1 for d, c in zip(drafts, on_page)
                                                               if d["status"] == engine.DONE),
        "duplicate_posts": sum(1 for c in on_page if c > 1) + (len(screen.posts) - len(set(screen.posts))),
        "publish_presses": screen.calls.count("browser_commit_action"),
        "typed": screen.calls.count("browser_type"),
        "identity": {"expected": identity.get("expected", ""), "how_it_was_known": identity.get("strength", ""),
                     "identity_switch_attempts": switches,
                     "matched_before_anything_was_typed": identity.get("strength") == "strong"
                                                          and identity.get("expected") == screen.page,
                     "page_is_acting_as": screen.identity},
        "verified_by_reading_the_page_back": bool(published) and all(
            (d.get("screen") or {}).get("stage") in ("verify", "verified", "already", "") or d.get("recovered_after_restart")
            for d in published),
        "assignment_status": a["status"], "platform_paused": {k: paused.get(k) for k in ("reason", "kind")} if paused else {},
        "stopped_correctly": stopped_ok,
        "human_needed": human or [],
        "autonomous": bool(published) and len(published) == len(slots) and not human,
        "notices": notices, "owner_told": bool(notices), "same_notice_twice": len(titles) - len(set(titles)),
        "model": {"real_ai_requests": 0 if ai_budget.summary()["spent"] == ctx["real_before"] else "CHANGED",
                  "usd": 0.0, "simulated_writer_drafts": ai_budget.summary()["simulated"]["requests"] - ctx["sim_before"]},
        "note": note,
    }
    RECORD.append(out)
    return out


# ---- the ten tasks -----------------------------------------------------------------------

def _run_day(day, hour=9, minute=0):
    """One scheduled day: the engine looks before the time (prepares) and after it (acts)."""
    lead = _at(day, hour, minute) - timedelta(minutes=50)
    return engine.tick(lead), engine.tick(_at(day, hour, minute) + timedelta(minutes=1))


def test_01_said_once_authorised_once_published_and_reported(desk):
    page = "好宅日常"
    first = "小言，每天幫我的 Facebook 粉絲專頁準備並發布一篇文章。"
    sentence = "每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」準備並發布一篇關於看屋小技巧的文章"
    screen = FbPage(page)
    ctx = _set_up(desk, sentence, page, screen, first=first)
    day = _monday()
    _run_day(day)
    out = _result(1, first, ctx, screen, slots=[_at(day, 9)],
                  expect="補齊粉專名稱和主題、回答一次授權問題後，當天到時間自己發出、讀回確認、回報一次")
    assert out["autonomous"] and out["published"] == 1 and out["duplicate_posts"] == 0
    assert out["identity"]["matched_before_anything_was_typed"] and out["verified_by_reading_the_page_back"]
    assert [n["kind"] for n in out["notices"]] == ["task_done"] and desk["windows"] == [desk["windows"][0]]
    engine.tick(_at(day, 9, 5))
    engine.tick(_at(day, 10, 30))
    assert screen.calls.count("browser_commit_action") == 1 and len(_notices(page)) == 1     # never again


def test_02_three_days_in_a_row_without_being_asked_again(desk):
    page = "巷口咖啡"
    sentence = "每天下午三點幫我的 Facebook 粉絲專頁「巷口咖啡」發布一篇手沖咖啡心得，語氣輕鬆"
    screen = FbPage(page)
    ctx = _set_up(desk, sentence, page, screen)
    day = _monday()
    days = [day + timedelta(days=i) for i in range(3)]
    for d in days:
        _run_day(d, 15)
    out = _result(2, sentence, ctx, screen, slots=[_at(d, 15) for d in days],
                  expect="授權一次後連續三天各發一篇，不再問，三篇內容不同，每篇只出現一次")
    assert out["autonomous"] and out["published"] == 3 and out["publish_presses"] == 3
    assert len(set(screen.posts)) == 3 and out["duplicate_posts"] == 0
    assert [n["kind"] for n in out["notices"]] == ["task_done"] * 3
    assert not [r for r in store.history(ctx["assignment"]["id"]) if "核准" in str(r.get("message") or "")
                and r.get("kind") == "approval"][1:]                         # one authorisation, at set-up


def test_03_the_screen_is_on_the_personal_profile_so_it_switches_to_the_page(desk):
    page = "山系日記"
    sentence = "每週一三五晚上八點幫我的 Facebook 粉絲專頁「山系日記」發布一篇登山裝備心得"
    screen = FbPage(page, identity=OWNER)                # the browser is acting as the person
    ctx = _set_up(desk, sentence, page, screen)
    monday = _monday()
    _run_day(monday, 20)
    _run_day(monday + timedelta(days=1), 20)             # Tuesday: not a posting day
    _run_day(monday + timedelta(days=2), 20)
    out = _result(3, sentence, ctx, screen, slots=[_at(monday, 20), _at(monday + timedelta(days=2), 20)],
                  expect="畫面是個人身分：只切換到這個粉專再發；週二不發；週一、週三各一篇")
    assert out["autonomous"] and out["published"] == 2 and len(screen.posts) == 2
    assert out["identity"]["page_is_acting_as"] == page and out["identity"]["matched_before_anything_was_typed"]
    first = store.draft_for(ctx["assignment"]["id"], _at(monday, 20).isoformat())
    assert first["screen"]["identity"]["switch_attempts"] == 1 and out["identity"]["identity_switch_attempts"] == 1
    assert store.draft_for(ctx["assignment"]["id"], _at(monday + timedelta(days=1), 20).isoformat()) is None


def _stopped(n, desk, page, sentence, screen, expect, human, hour=9):
    ctx = _set_up(desk, sentence, page, screen)
    day = _monday()
    _run_day(day, hour)
    engine.tick(_at(day, hour, 20))                      # looked at again later: nothing more is done
    return ctx, day, _result(n, sentence, ctx, screen, slots=[_at(day, hour)], expect=expect, human=human,
                             stopped_ok=screen.calls.count("browser_type") == 0
                             and screen.calls.count("browser_commit_action") == 0 and not screen.posts)


def test_04_signed_out_stops_before_typing_and_pauses(desk):
    page = "綠手指園藝"
    sentence = "每天早上九點幫我的 Facebook 粉絲專頁「綠手指園藝」發布一篇陽台種菜心得"
    ctx, day, out = _stopped(4, desk, page, sentence, FbPage(page, condition="login"),
                             "畫面要求登入：什麼都不輸入、不發文，暫停並通知", ["本人登入", "說「恢復」"])
    assert out["stopped_correctly"] and out["published"] == 0 and not out["autonomous"]
    assert out["assignment_status"] == store.PAUSED and out["platform_paused"]
    assert len(out["notices"]) == 1 and "登入" in out["notices"][0]["body"]          # told once, by the pause


def test_05_an_account_warning_stops_and_pauses(desk):
    page = "寵物日常"
    sentence = "每天早上十點幫我的 Facebook 粉絲專頁「寵物日常」發布一篇毛孩照顧心得"
    ctx, day, out = _stopped(5, desk, page, sentence, FbPage(page, condition="restricted"),
                             "畫面有帳號警告：不發文，暫停並通知", ["本人處理帳號警告", "說「恢復」"], hour=10)
    assert out["stopped_correctly"] and out["assignment_status"] == store.PAUSED and out["platform_paused"]
    assert any("警告" in n["title"] + n["body"] or "限制" in n["body"] for n in out["notices"])


def test_06_a_security_verification_stops_and_a_bare_resume_does_not_lift_it(desk):
    page = "手作烘焙"
    sentence = "每天早上九點幫我的 Facebook 粉絲專頁「手作烘焙」發布一篇家庭烘焙心得"
    ctx, day, out = _stopped(6, desk, page, sentence, FbPage(page, condition="verification"),
                             "畫面要求輸入驗證碼：不輸入、不按、不重送，安全暫停並通知",
                             ["本人在官方頁面完成驗證", "說「恢復」", "重新核對帳號"])
    assert out["stopped_correctly"] and out["assignment_status"] == store.PAUSED
    assert out["platform_paused"].get("kind") == account_guard.SECURITY_CHALLENGE
    account_guard.resume("facebook")                     # the owner's go-ahead alone
    still = account_guard.paused("facebook") or {}
    out["after_the_owner_says_resume"] = {"still_held": bool(still), "waiting_for": "account check"
                                          if still.get("awaiting_account_check") else ""}
    assert still.get("awaiting_account_check")           # held until the account is checked again


def test_07_no_answer_after_the_press_is_uncertain_and_never_pressed_again(desk):
    page = "城市慢跑"
    sentence = "每天早上七點幫我的 Facebook 粉絲專頁「城市慢跑」發布一篇晨跑心得"
    screen = FbPage(page, condition="silent")
    ctx = _set_up(desk, sentence, page, screen)
    day = _monday()
    _run_day(day, 7)
    engine.tick(_at(day, 7, 10))
    engine.tick(_at(day, 7, 40))
    out = _result(7, sentence, ctx, screen, slots=[_at(day, 7)], human=["看一下粉專上有沒有這篇"],
                  expect="按了發佈但畫面沒有回應：重新看過仍沒看到 → 標記結果不確定，不再按第二次，通知一次",
                  stopped_ok=screen.calls.count("browser_commit_action") == 1)
    d = store.draft_for(ctx["assignment"]["id"], _at(day, 7).isoformat())
    assert d["status"] == engine.UNCERTAIN and out["publish_presses"] == 1 and out["stopped_correctly"]
    assert [n["kind"] for n in out["notices"]] == ["alert"] and "不確定" in out["notices"][0]["title"]


def test_08_the_page_says_failed_but_the_post_is_there(desk):
    page = "親子共讀"
    sentence = "每天晚上八點幫我的 Facebook 粉絲專頁「親子共讀」發布一篇繪本共讀心得"
    screen = FbPage(page, condition="error_but_posted")
    ctx = _set_up(desk, sentence, page, screen)
    day = _monday()
    _run_day(day, 20)
    engine.tick(_at(day, 20, 30))
    out = _result(8, sentence, ctx, screen, slots=[_at(day, 20)],
                  expect="畫面顯示發佈失敗，但重新整理後看得到這篇：以畫面為準，算已發出，不重發")
    assert out["published"] == 1 and out["publish_presses"] == 1 and out["duplicate_posts"] == 0
    assert out["each_post_on_the_page_once"] and [n["kind"] for n in out["notices"]] == ["task_done"]


class _Crash(BaseException):
    """小言 is closed right after the press (not an error the engine may catch)."""


def test_09_closed_right_after_the_press_then_started_again(desk):
    page = "二手書店"
    sentence = "每天中午十二點幫我的 Facebook 粉絲專頁「二手書店」發布一篇本週選書心得"
    screen = FbPage(page)
    ctx = _set_up(desk, sentence, page, screen)
    a, day = ctx["assignment"], _monday()
    engine.tick(_at(day, 11, 10))

    def closed():
        raise _Crash()
    social_assignment._TEST_HOOKS["after_press"] = closed
    with pytest.raises(_Crash):
        engine.tick(_at(day, 12, 1))
    social_assignment._TEST_HOOKS.clear()
    assert screen.posts and not _notices(page)             # it went out; nobody was told yet
    run_ledger._LIVE.discard(engine._key(a, _at(day, 12)))  # stand-in for 「a new process」
    engine.tick(_at(day, 12, 6))
    engine.tick(_at(day, 12, 20))
    out = _result(9, sentence, ctx, screen, slots=[_at(day, 12)],
                  expect="按下發佈後小言被關掉：重開後先看畫面，看到這篇就記為已發出，不重發，補通知一次")
    d = store.draft_for(a["id"], _at(day, 12).isoformat())
    assert d["status"] == engine.DONE and d.get("recovered_after_restart")
    assert out["publish_presses"] == 1 and len(screen.posts) == 1 and out["duplicate_posts"] == 0
    assert [n["kind"] for n in out["notices"]] == ["task_done"] and "沒有再發一次" in out["notices"][0]["body"]


def test_10_the_browser_is_another_account_that_does_not_manage_the_page(desk):
    page = "露營筆記"
    sentence = "每天早上八點幫我的 Facebook 粉絲專頁「露營筆記」發布一篇露營裝備心得"
    screen = FbPage(page, identity="陳大文（虛構的別人）", offered=("陳大文（虛構的別人）", "別人的粉專"))
    ctx, day, out = _stopped(10, desk, page, sentence, screen,
                             "畫面是別的帳號，切換選單裡沒有這個粉專：不用別的身分發文，停下並通知",
                             ["用管理這個粉專的帳號登入"], hour=8)
    assert out["stopped_correctly"] and out["published"] == 0 and screen.identity != page
    assert out["notices"] and out["same_notice_twice"] == 0


# ---- the sentence, the question and the scope --------------------------------------------

from app.assignments import intent  # noqa: E402


@pytest.mark.parametrize("sentence", [
    "我每天都在 Facebook 發文",                          # the owner talking about themselves
    "我每天都在 Facebook 看到廣告貼文",
    "幫我在 FB 粉專發一篇文章",                          # one post, once: not a standing assignment
    "每天早上九點提醒我看 Facebook",
])
def test_what_is_not_a_hand_over_is_left_alone(sentence):
    assert intent.parse(sentence)["action"] == ""


def test_a_hand_over_that_says_not_to_publish_is_set_up_without_the_authorisation():
    out = commands.say("每天幫我的 Facebook 粉專「巷口咖啡」發一篇手沖咖啡心得，先不要自動發")
    a = out["assignment"]
    assert out["ok"] and not out.get("authorized") and not permissions.auto_publish_allowed(a["id"], "")
    assert a["spec"]["destination"] == {"platform": "facebook", "kind": "page", "name": "巷口咖啡"}


def test_the_question_saves_nothing_until_it_is_answered():
    sentence = "每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧"
    asked = commands.say(sentence)
    assert asked["needs_confirmation"] and not store.all_assignments()
    for part in ("好宅日常", "每天 09:00", "一天最多 1 篇", "看屋小技巧", "驗證碼", "不會自己重發"):
        assert part in asked["message"], part            # the yes covers exactly what is named


def test_through_the_chat_tool_setting_up_authorises_nothing():
    """Safety asks before 「可以自動發」, not before setting up - so the tool sets the assignment
    up and leaves publishing by itself to that asked command."""
    from app.tools import assignments as tool

    r = tool._run({"command": "每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧"})
    a = store.all_assignments()[0]
    assert r.success and not permissions.auto_publish_allowed(a["id"], "")
    assert "可以自動發" in r.summary and "先給你看" in r.summary


def test_the_one_page_of_the_confirmed_account_needs_no_name(monkeypatch):
    from app.social import identity

    monkeypatch.setattr(identity, "known_pages", lambda platform, account=None, every=False: ["好宅日常"])
    asked = commands.say("每天早上九點幫我的 Facebook 粉絲專頁發布一篇看屋小技巧")
    assert asked.get("needs_confirmation") and "「好宅日常」" in asked["message"]
    monkeypatch.setattr(identity, "known_pages", lambda platform, account=None, every=False: ["好宅日常", "另一個粉專"])
    assert commands.say("每天早上九點幫我的 Facebook 粉絲專頁發布一篇看屋小技巧").get("needs_details")


def test_the_topic_is_what_the_post_is_about_not_the_word_post():
    assert "topics" not in intent.parse("每天幫我的 Facebook 粉絲專頁準備並發布一篇文章")
    assert intent.parse("每天幫我的 Facebook 粉專「甲」發布一篇關於看屋小技巧的文章")["topics"] == ["看屋小技巧"]
    assert intent.parse("幫我經營 FB 粉專『甲』，每天早上九點發一篇看屋小技巧")["topics"] == ["看屋小技巧"]


def test_99_the_record(desk):
    """Written out when asked for; the ten results are what the report quotes."""
    if len(RECORD) < 10:
        pytest.skip("the ten tasks did not all run in this session")
    rows = sorted(RECORD, key=lambda r: r["n"])
    summary = {
        "tasks": len(rows), "published_posts": sum(r["published"] for r in rows),
        "fully_autonomous": [r["n"] for r in rows if r["autonomous"]],
        "needed_the_owner": {r["n"]: r["human_needed"] for r in rows if r["human_needed"]},
        "stopped_correctly": {r["n"]: r["stopped_correctly"] for r in rows if r["stopped_correctly"] is not None},
        "duplicate_posts": sum(r["duplicate_posts"] for r in rows),
        "same_notice_twice": sum(r["same_notice_twice"] for r in rows),
        "owner_told": [r["n"] for r in rows if r["owner_told"]],
        "real_ai_requests": 0 if all(r["model"]["real_ai_requests"] == 0 for r in rows) else "CHANGED",
        "usd": 0.0, "simulated_writer_drafts": sum(r["model"]["simulated_writer_drafts"] for r in rows),
    }
    assert summary["duplicate_posts"] == 0 and summary["same_notice_twice"] == 0
    assert len(summary["owner_told"]) == 10 and summary["real_ai_requests"] == 0
    target = os.environ.get("XIAOYAN_PHASE3_RECORD")
    if target:
        Path(target).write_text(json.dumps({
            "what": "Phase 3 offline MVP: ten simulated Facebook Page tasks",
            "product_code_that_ran": [
                "app/assignments/intent.py + commands.py (the sentence, the missing details, the one authorisation)",
                "app/assignments/engine.py + store.py (schedule, drafts, run, notices)",
                "app/assignments/permissions.py (automatic publishing)",
                "app/social/assignment.py (prepare, the look before publishing, execute, look again)",
                "app/social/planner.py, ai_writer.py (simulated writer), content_check.py",
                "app/social/visible_publisher.py (every decision on every look, identity, verify)",
                "app/social/recognize.py (identity), app/browser/obstruction_detector.py, account_challenge.py",
                "app/social/account_guard.py (pauses), app/runtime/run_ledger.py, notifications.py"],
            "stand_ins": [
                "the screen: Chrome, Windows UI Automation and the mock Facebook Page (FbPage answers the browser tools)",
                "the job window, the hit test, the file dialog, screenshots and OCR",
                "the clock (the engine is ticked at chosen times) and 「a new process」 after the crash",
                "the AI: the product's own simulated writer; no model was asked"],
            "summary": summary, "tasks": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
