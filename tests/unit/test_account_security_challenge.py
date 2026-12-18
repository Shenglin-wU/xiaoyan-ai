"""Phase 0, 2026-12-07: when a site asks the account holder for a security verification,
automation stops - in every run - and nothing types, pastes, presses or resends a code.

The pages are simulated page reads (what the runtime's accessibility read returns: the
address and the controls' roles and names), written from the public look of each platform.
No browser, no network, no model, no real account."""

from __future__ import annotations

import pytest

from app.agent import executor, loop, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.browser import account_challenge as ac
from app.browser import runtime_router
from app.safety import credential_guard
from app.social import account_guard
from app.tools import results


def els(*pairs):
    return [{"role": r, "name": n} for r, n in pairs]


THREADS_SMS = ("https://www.threads.com/", els(
    ("text", "輸入 6 位數簡訊確認碼"), ("text", "我們已將確認碼傳送至以 36 結尾的手機號碼"),
    ("edit", "確認碼"), ("button", "下一步"), ("link", "重新傳送確認碼")))
IG_CHALLENGE = ("https://www.instagram.com/challenge/?next=%2F", els(
    ("text", "幫助我們確認這個帳號屬於你"), ("button", "傳送安全碼")))
FB_CHECK = ("https://www.facebook.com/checkpoint/1500000000000001/", els(
    ("text", "安全檢查"), ("text", "請確認是你本人"), ("button", "繼續")))
EN_OTP = ("https://accounts.example.com/signin/verify", els(
    ("text", "Enter the 6-digit code we sent to +1 •••• 12"), ("edit", ""), ("button", "Continue"),
    ("link", "Resend code")))
ARTICLE = ("https://news.example.com/scam-alert", els(
    ("link", "首頁"), ("searchbox", "搜尋"), ("heading", "詐騙集團新手法：假冒客服要你唸出簡訊驗證碼"),
    *[("text", "警方提醒，任何人打電話要你提供簡訊驗證碼都是詐騙，銀行和平台都不會向你索取驗證碼，"
               "接到這類電話請直接掛斷並撥打 165 反詐騙專線查證。") for _ in range(12)],
    ("edit", "留言"), ("button", "送出留言")))


# ---- 1-5: what is and is not a challenge ----------------------------------------------
@pytest.mark.parametrize("page,kind", [(THREADS_SMS, ac.SMS_CODE), (IG_CHALLENGE, ac.SECURITY_CHECK),
                                       (FB_CHECK, ac.SECURITY_CHECK), (EN_OTP, None)])
def test_challenges_are_recognised(page, kind):
    url, controls = page
    v = ac.detect(url=url, elements=controls)
    assert v["challenge"], v
    if kind:
        assert v["kind"] == kind


def test_other_challenge_kinds():
    email = ac.detect(elements=els(("text", "我們已寄送驗證碼到你的電子郵件 a***@example.com"),
                                   ("edit", "驗證碼"), ("button", "確認")))
    assert email["challenge"] and email["kind"] == ac.EMAIL_CODE
    app_code = ac.detect(elements=els(("text", "Two-factor authentication"),
                                      ("text", "Enter the code from your authentication app"),
                                      ("edit", "Code"), ("button", "Verify")))
    assert app_code["challenge"] and app_code["kind"] == ac.AUTHENTICATOR
    restricted = ac.detect(url="https://www.facebook.com/", elements=els(("text", "你的帳號已被暫時限制"),
                                                                          ("button", "了解詳情")))
    assert restricted["challenge"] and restricted["kind"] == ac.RESTRICTED
    meta_auth = ac.detect(url="https://www.facebook.com/auth_platform/codesubmit/?encrypted_context=x")
    assert meta_auth["challenge"]


def test_an_article_about_codes_is_not_a_challenge():
    url, controls = ARTICLE
    assert not ac.detect(url=url, elements=controls)["challenge"]
    from app.agent import session_readiness
    from app.browser import obstruction_detector

    blockers = session_readiness.detect_page_blockers(controls)
    assert not blockers["two_factor_required"] and not blockers["captcha_detected"]
    assert not obstruction_detector.detect(controls).get("needs_user_attention")
    # Nor a coupon, a search box, a normal feed.
    for page in (els(("edit", "優惠碼"), ("button", "套用")), els(("searchbox", "搜尋")),
                 els(("edit", "王小明，在想些什麼？"), ("button", "發佈"))):
        assert not ac.detect(elements=page)["challenge"]


def test_the_shared_rule_is_used_by_every_reader():
    from app.agent import session_readiness
    from app.browser import checkpoint_detector, obstruction_detector

    url, controls = THREADS_SMS
    assert session_readiness.detect_page_blockers(controls)["two_factor_required"]
    assert obstruction_detector.detect(controls)["reason"] == "two_factor_required"
    assert checkpoint_detector.detect(url=IG_CHALLENGE[0])["checkpoint"]
    assert checkpoint_detector.detect(url="https://www.facebook.com/auth_platform/codesubmit/")["checkpoint"]


# ---- 10: the hard guard: code fields and challenge pages ------------------------------
def test_a_code_field_is_refused_before_any_key(monkeypatch):
    for name in ("確認碼", "驗證碼", "安全碼", "6 位數代碼", "Security code", "Enter code", "OTP", "code"):
        refused = credential_guard.check("123456", field_is_password=False, field_name=name)
        assert refused and refused["error_type"] == credential_guard.CODE_FIELD, name
    for name in ("優惠碼", "搜尋", "姓名", "郵遞區號"):
        assert credential_guard.check("123456", field_is_password=False, field_name=name) is None, name


def test_typing_into_a_focused_code_field_sends_no_key(monkeypatch):
    from app.browser import existing_browser_executor as ex
    from app.browser import windows_uia_bridge as bridge

    sent = []
    monkeypatch.setattr(bridge, "focused_value",
                        lambda window=None: {"available": True, "role": "edit", "name": "確認碼",
                                             "password": False, "value": ""})
    from app.desktop.drivers import keyboard

    for name in ("send_text", "send_text_guarded", "press_key"):
        monkeypatch.setattr(keyboard, name, lambda *a, **k: sent.append(a))
    r = ex.type_text("123456", window=111)
    assert r["error_type"] == credential_guard.CODE_FIELD and r["chars"] == 0
    assert sent == []


@pytest.fixture
def runtime(monkeypatch):
    """The browser runtime with the page reads stood in: every call that would have
    reached the page is recorded."""
    reached: list[str] = []
    page = {"url": "", "elements": []}
    monkeypatch.setattr(runtime_router, "runtime_mode", lambda: runtime_router.EXISTING_UIA)
    monkeypatch.setattr(runtime_router, "_window_we_work_in", lambda: "111")
    monkeypatch.setattr(runtime_router, "current_address", lambda: page["url"])

    def existing(action, payload):
        reached.append(action)
        if action == "snapshot":
            return {"success": True, "url": page["url"], "elements": list(page["elements"]),
                    "revision": len(reached)}
        return {"success": True, "action": action}

    monkeypatch.setattr(runtime_router, "_existing_uia_execute", existing)
    # The page as it is NOW (what the read right before an action sees): the same page dict,
    # so a test can change the page between the planned read and the action.
    fresh_reads = []

    def fresh(handle):
        fresh_reads.append(handle)
        if page.get("unreadable"):
            return {"available": False, "elements": []}
        return {"available": True, "elements": list(page.get("now", page["elements"]))}

    monkeypatch.setattr(runtime_router, "_fresh_page", fresh)
    page["fresh_reads"] = fresh_reads
    runtime_router._PLATFORM_OF_WINDOW.clear()
    ac.forget_all()
    account_guard.forget_all()
    yield reached, page
    ac.forget_all()
    account_guard.forget_all()


ACTING = ("act_by_ref", "type", "press_key", "select_option", "set_field", "commit_action",
          "click_visual_target", "upload_file")


def test_every_action_on_a_challenge_page_is_refused_before_it_reaches_the_page(runtime):
    reached, page = runtime
    page["url"], page["elements"] = THREADS_SMS
    r = runtime_router.execute("snapshot", {})
    assert r.get("security_challenge", {}).get("kind") == ac.SMS_CODE
    reached.clear()
    for action in ACTING:
        out = runtime_router.execute(action, {"target_ref": "e1", "text": "123456", "key": "Enter"})
        assert out["error_type"] == ac.REASON, action
    assert reached == []                                # nothing typed, pressed or resent
    assert account_guard.paused("threads")["kind"] == account_guard.SECURITY_CHALLENGE


def test_the_owner_verifying_by_hand_is_not_touched(runtime):
    """Nothing here hooks the keyboard or the mouse: the guard is in 小言's own calls only.
    Once the page is no longer a challenge, reading it clears the window's hold (the account
    pause stays until the owner says to resume)."""
    reached, page = runtime
    page["url"], page["elements"] = THREADS_SMS
    runtime_router.execute("snapshot", {})
    page["url"], page["elements"] = "https://www.threads.com/", els(("link", "首頁"), ("link", "個人檔案"))
    runtime_router.execute("snapshot", {})
    assert ac.on_page("111") is None
    assert account_guard.paused("threads")                      # still paused for 小言


def test_an_article_page_is_not_held(runtime):
    reached, page = runtime
    page["url"], page["elements"] = ARTICLE
    runtime_router.execute("snapshot", {})
    reached.clear()
    assert runtime_router.execute("act_by_ref", {"target_ref": "e1"}).get("success")
    assert reached == ["act_by_ref"] and not account_guard.all_paused()


# ---- 6: a conversation meets a verification: the turn ends ------------------------------
def test_a_conversation_that_meets_a_verification_stops_and_types_nothing(monkeypatch):
    ran = []

    def run_tool(name, args, **kw):
        ran.append(name)
        if name == "browser_snapshot":
            return results.ok("已看過頁面", {"url": THREADS_SMS[0],
                                         "obstruction": {"reason": "security_challenge", "needs_user_attention": True}},
                              executed=True, verified=True)
        return results.ok("ok", executed=True, verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    steps = [ProviderResponse(tool_calls=[ToolCall("browser_snapshot", {}, "c1")]),
             ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "e3", "text": "123456"}, "c2")]),
             ProviderResponse(text="已經幫你輸入驗證碼並送出。")]
    turn_context.set_owner_text("幫我在脆發一篇今天的房市新聞")
    env = loop.run_tool_loop(ScriptedProvider(steps), "幫我在脆發一篇今天的房市新聞", conversation_id="ch-1")
    assert ran == ["browser_snapshot"]                 # the code was never typed
    text = str(env.get("friendly_message") or env.get("reply") or "")
    assert "驗證" in text and "不會輸入" in text


# ---- 7: a scheduled run meets it: the platform pauses, the post does not go out -----------
def test_a_verification_in_any_run_pauses_the_platform_and_its_posts():
    account_guard.forget_all()
    url, controls = IG_CHALLENGE
    for scheduled in (False, True):
        account_guard.forget_all()
        reason = account_guard.after({"success": True, "url": url, "elements": controls},
                                     address=lambda: url, scheduled=scheduled)
        assert reason == "帳號安全驗證" and account_guard.paused("instagram")
    # The obstruction names the detectors really return now pause too (they never matched).
    account_guard.forget_all()
    account_guard.after({"success": True, "url": "https://www.facebook.com/",
                         "obstruction": {"reason": "two_factor_required"}},
                        address=lambda: "https://www.facebook.com/", scheduled=False)
    assert account_guard.paused("facebook")
    # A plain sign-in page still pauses only a scheduled run (the owner signs in by hand).
    account_guard.forget_all()
    account_guard.after({"success": True, "url": "https://www.threads.com/",
                         "obstruction": {"reason": "login_required"}},
                        address=lambda: "https://www.threads.com/", scheduled=False)
    assert not account_guard.paused("threads")
    account_guard.forget_all()


def test_a_scheduled_post_on_a_paused_platform_is_skipped(runtime, monkeypatch):
    reached, page = runtime
    account_guard.pause("threads", "帳號安全驗證", "6 位數確認碼", kind=account_guard.SECURITY_CHALLENGE)
    page["url"], page["elements"] = THREADS_HOME
    out = runtime_router.execute("commit_action", {"target_ref": "e9"})
    assert out["error_type"] == account_guard.REFUSED and reached == []
    from datetime import datetime, timezone

    from app.runtime import proactive

    skipped = []
    monkeypatch.setattr(proactive, "_skip", lambda routine, current, status, title, body, kind:
                        skipped.append(status))
    routine = {"id": 77, "title": "每天早上在脆發房市新聞", "instruction": "在 Threads 發文：今天的房市新聞",
               "next_run_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat()}
    monkeypatch.setattr(proactive, "_posts_to", lambda r: "threads")
    assert proactive._before_run(routine, datetime.now(timezone.utc)) == "skipped_paused"
    assert skipped


# ---- 8: the pause survives a restart, and a damaged record holds everything -------------
def test_the_pause_is_kept_on_disk_and_a_damaged_record_holds_every_platform():
    account_guard.forget_all()
    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    path = account_guard._path()
    assert path.exists() and path.with_name(path.name + ".bak").exists()
    assert account_guard.paused("threads")                         # read back from disk
    path.write_text("{ broken", encoding="utf-8")                  # the main record damaged
    assert account_guard.paused("threads")                         # from the copy
    path.with_name(path.name + ".bak").write_text("{{", encoding="utf-8")
    assert account_guard.paused("facebook") and account_guard.paused("threads")   # unreadable: all held
    account_guard.forget_all()


# ---- 9: the owner's go-ahead + the account checked again ---------------------------------
def test_resuming_needs_the_owners_word_and_a_fresh_account_check(runtime):
    reached, page = runtime
    from app.safety import action_authorization as aa

    account_guard.pause("facebook", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    assert account_guard.resume("facebook")                # the owner said 「恢復」
    assert account_guard.paused("facebook") and account_guard.awaiting_account_check("facebook")
    page["url"], page["elements"] = "https://www.facebook.com/", els(("link", "首頁"))
    out = runtime_router.execute("act_by_ref", {"target_ref": "e1"})
    assert out["error_type"] == account_guard.REFUSED and "重新核對帳號" in out["error_message"]
    assert reached == []
    # A page that names someone else, or nobody, does not lift it.
    aa.confirm("facebook", "測試帳號甲")
    page["elements"] = els(("link", "首頁"))
    runtime_router.execute("snapshot", {})
    assert account_guard.paused("facebook")
    # 2026-12-09: the confirmed account's NAME or AVATAR on screen does not lift it either
    # (it used to, on any page read) ...
    for shown in (("link", "測試帳號甲的大頭貼照"), ("button", "測試帳號甲，在想些什麼？")):
        page["elements"] = els(("link", "首頁"), shown)
        runtime_router.execute("snapshot", {})
        assert account_guard.paused("facebook") and account_guard.awaiting_account_check("facebook")
    assert account_guard.note_account_verified("facebook", "測試帳號甲") is False
    # ... only the account check by its bound profile does.
    assert account_guard.note_account_verified("facebook", "測試帳號甲", by_profile=True)
    assert not account_guard.paused("facebook")
    # Where no such check exists the go-ahead is not even taken.
    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    assert account_guard.resume("threads") is False
    assert account_guard.paused("threads") and not account_guard.awaiting_account_check("threads")
    page["url"] = "https://www.threads.com/"
    out = runtime_router.execute("act_by_ref", {"target_ref": "e1"})
    assert out["error_type"] == account_guard.REFUSED and "沒有可靠的方式" in out["error_message"]


def test_a_new_challenge_overrides_an_earlier_go_ahead():
    account_guard.forget_all()
    account_guard.pause("facebook", "帳號安全驗證", "安全檢查", kind=account_guard.SECURITY_CHALLENGE)
    account_guard.resume("facebook")
    assert account_guard.awaiting_account_check("facebook")
    assert account_guard.pause("facebook", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    assert not account_guard.awaiting_account_check("facebook")   # back to fully paused
    assert account_guard.note_account_verified("facebook") is False   # a check alone does not resume
    assert account_guard.paused("facebook")
    account_guard.forget_all()


# ---- 5 (owner's list): the harness never answers for the owner --------------------------
def test_no_script_writes_answers_into_a_console_or_the_test_ball():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "scripts"
    for f in root.rglob("*.py"):
        text = f.read_text(encoding="utf-8", errors="replace")
        assert "WriteConsoleInput" not in text, f
    harness = (root / "acceptance" / "p2_orb.py").read_text(encoding="utf-8")
    assert "an answer to a question is the owner's own" in harness


# ======================================================================================
# The page read again right before acting (2026-12-07): a page that turned into a
# verification after the read an action was planned on. Through the runtime's execution
# path (runtime_router.execute; the Windows calls below it stood in).
# ======================================================================================
THREADS_HOME = ("https://www.threads.com/", els(("link", "首頁"), ("link", "個人檔案"), ("button", "新串文"),
                                                 ("edit", "有什麼新鮮事？"), ("button", "發佈")))


def _read_home(runtime):
    reached, page = runtime
    page["url"], page["elements"] = THREADS_HOME
    page.pop("now", None)
    runtime_router.execute("snapshot", {})
    reached.clear()
    return reached, page


def test_a_normal_social_page_is_acted_on(runtime):
    reached, page = _read_home(runtime)
    for action in ("act_by_ref", "press_key", "type"):
        assert runtime_router.execute(action, {"target_ref": "e3", "key": "Tab", "text": "hi"}).get("success")
    assert reached == ["act_by_ref", "press_key", "type"]
    assert len(page["fresh_reads"]) >= 3 and not account_guard.all_paused()


def test_a_page_that_turned_into_a_verification_refuses_the_next_click(runtime):
    reached, page = _read_home(runtime)
    page["now"] = THREADS_SMS[1]                        # it changed after the read
    out = runtime_router.execute("act_by_ref", {"target_ref": "e3"})
    assert out["error_type"] == ac.REASON and out.get("rechecked_before_action")
    assert reached == [] and account_guard.paused("threads")["kind"] == account_guard.SECURITY_CHALLENGE


def test_a_page_that_turned_into_a_verification_refuses_enter(runtime):
    reached, page = _read_home(runtime)
    page["now"] = THREADS_SMS[1]
    for key in ("Enter", "Tab", "ctrl+v"):
        assert runtime_router.execute("press_key", {"key": key})["error_type"] == ac.REASON
    assert reached == []


def test_invoke_real_click_visual_click_and_steps_cannot_go_around_it(runtime):
    """act_by_ref holds both the UIA Invoke and its checked real-click fallback: neither runs
    when it is refused. The picture-target click, a submit, a fill and every step of a batch
    are refused the same way."""
    reached, page = _read_home(runtime)
    page["now"] = THREADS_SMS[1]
    for action in ("act_by_ref", "click_visual_target", "commit_action", "set_field", "select_option"):
        assert runtime_router.execute(action, {"target_ref": "e3", "text": "123456"})["error_type"] == ac.REASON
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    r = dispatch("browser_steps", {"steps": [{"do": "click", "target_ref": "e3"}, {"do": "key", "key": "Enter"}]})
    assert not r.success
    assert reached == []


def test_a_verification_that_appears_late_is_still_caught(runtime):
    reached, page = runtime
    page["url"], page["elements"] = "https://www.threads.com/", els(("text", "載入中…"))
    runtime_router.execute("snapshot", {})              # read while it was still loading
    reached.clear()
    page["now"] = THREADS_SMS[1]                         # the challenge came afterwards
    assert runtime_router.execute("act_by_ref", {"target_ref": "e1"})["error_type"] == ac.REASON
    assert reached == []


def test_a_page_that_cannot_be_read_before_acting_is_not_acted_on(runtime):
    reached, page = _read_home(runtime)
    page["unreadable"] = True
    out = runtime_router.execute("act_by_ref", {"target_ref": "e3"})
    assert out["error_type"] == "page_unreadable_before_action" and reached == []


def test_an_unreadable_address_does_not_turn_the_check_off(runtime, monkeypatch):
    reached, page = _read_home(runtime)
    monkeypatch.setattr(runtime_router, "current_address", lambda: "")
    page["now"] = THREADS_SMS[1]
    assert runtime_router.execute("act_by_ref", {"target_ref": "e3"})["error_type"] == ac.REASON
    assert reached == []


def test_an_account_warning_found_right_before_acting_pauses_too(runtime):
    reached, page = _read_home(runtime)
    page["now"] = els(("text", "我們限制了你的帳號"), ("button", "了解詳情"), *THREADS_HOME[1])
    out = runtime_router.execute("act_by_ref", {"target_ref": "e3"})
    assert out["error_type"] == account_guard.REFUSED and reached == []
    assert account_guard.paused("threads")


def test_other_sites_and_articles_are_not_slowed_or_held(runtime):
    reached, page = runtime
    page["url"], page["elements"] = "https://news.example.com/a", ARTICLE[1]
    runtime_router.execute("snapshot", {})
    reached.clear()
    page["fresh_reads"].clear()
    assert runtime_router.execute("act_by_ref", {"target_ref": "e1"}).get("success")
    assert page["fresh_reads"] == []                    # not a social platform: no extra read
    # A news article ON a social platform is not a verification either.
    page["url"], page["elements"] = "https://www.facebook.com/news/1", ARTICLE[1]
    runtime_router.execute("snapshot", {})
    reached.clear()
    assert runtime_router.execute("act_by_ref", {"target_ref": "e1"}).get("success")
    assert reached == ["act_by_ref"] and not account_guard.all_paused()


def test_the_pause_holds_in_a_new_process_and_is_not_lifted_without_the_owner(tmp_path):
    import os
    import subprocess
    import sys

    data = tmp_path / "data"
    code = r"""
import os, sys
sys.path.insert(0, {root!r})
from app.social import account_guard
from app.browser import runtime_router
step = sys.argv[1]
if step == "pause":
    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    print("paused")
else:
    runtime_router.runtime_mode = lambda: runtime_router.EXISTING_UIA
    runtime_router._window_we_work_in = lambda: "111"
    runtime_router.current_address = lambda: "https://www.threads.com/"
    runtime_router._fresh_page = lambda h: {{"available": True, "elements": [{{"role": "button", "name": "新串文"}}]}}
    reached = []
    runtime_router._existing_uia_execute = lambda a, p: reached.append(a) or {{"success": True}}
    out = runtime_router.execute("act_by_ref", {{"target_ref": "e1"}})
    print(bool(account_guard.paused("threads")), out.get("error_type"), reached)
""".format(root=str(__import__("pathlib").Path(__file__).resolve().parents[2]))
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(data)}
    first = subprocess.run([sys.executable, "-X", "utf8", "-c", code, "pause"], env=env, capture_output=True,
                           text=True, timeout=120)
    assert "paused" in first.stdout, first.stderr[-800:]
    second = subprocess.run([sys.executable, "-X", "utf8", "-c", code, "act"], env=env, capture_output=True,
                            text=True, timeout=120)
    assert second.stdout.strip().splitlines()[-1] == "True social_account_paused []", second.stderr[-800:]


def test_resuming_goes_through_the_owners_question(runtime):
    from app.agent import executor

    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    asked = executor.run_tool("social_schedule_posts", {"action": "resume", "platform": "threads"})
    assert not asked.success                             # a question for the owner, unanswered
    assert account_guard.paused("threads") and not account_guard.awaiting_account_check("threads")
