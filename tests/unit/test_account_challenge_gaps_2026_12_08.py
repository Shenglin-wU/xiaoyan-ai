"""Phase 0, second look (2026-12-08): the gaps left after the first round of 「an account
security verification stops automation」.

The pages are simulated page reads (address + the controls' roles and names). No browser,
no network, no model, no real account, no key sent."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.browser import account_challenge as ac
from app.browser import page_privacy, runtime_router
from app.browser import windows_uia_bridge as bridge
from app.safety import credential_guard
from app.social import account_guard

from tests.unit.test_account_security_challenge import ARTICLE, THREADS_SMS, els, runtime  # noqa: F401

FEED = ("https://www.threads.com/", els(("link", "首頁"), ("link", "個人檔案"), ("button", "新串文")))
LONG = [("text", "這一題要你把陣列排序後找出第 k 大的數字，時間限制一秒，記憶體限制 256 MB，範例輸入與輸出如下。")] * 14


# ---- the address alone -----------------------------------------------------------------
def test_an_ordinary_page_under_a_generic_word_is_not_a_challenge():
    """A coding site's /challenge/ page, a model 「checkpoint」 page: long, says nothing about
    a verification, has no code field."""
    for url in ("https://code.example.com/challenge/two-sum", "https://models.example.com/checkpoint/v3",
                "https://code.example.com/challenges/", "https://ml.example.com/checkpoints/latest"):
        assert not ac.detect(url=url, elements=els(("heading", "每日一題"), *LONG, ("button", "送出答案")))["challenge"], url
    # /challenges/ and /checkpoints/ are other words altogether, even with nothing else known.
    assert not ac.detect(url="https://code.example.com/challenges/")["challenge"]
    assert not ac.detect(url="https://ml.example.com/checkpoints/latest")["challenge"]


def test_the_platforms_own_challenge_addresses_still_stop():
    assert ac.detect(url="https://www.instagram.com/challenge/?next=%2F")["challenge"]
    assert ac.detect(url="https://www.facebook.com/checkpoint/1500000000000001/")["challenge"]
    # On an account platform the address is enough even when the page read came back long.
    assert ac.detect(url="https://www.facebook.com/checkpoint/1501/", elements=els(*LONG))["challenge"]
    # Another site: the address counts when the page is little else, or says so itself.
    assert ac.detect(url="https://shop.example.com/challenge/", elements=els(("text", "請稍候"), ("button", "繼續")))["challenge"]
    assert ac.detect(url="https://shop.example.com/challenge/",
                     elements=els(*LONG, ("text", "我們已將驗證碼傳送到你的手機"), ("edit", "驗證碼")))["challenge"]
    # A path only a verification uses needs nothing else.
    assert ac.detect(url="https://id.example.com/two_factor/verify", elements=els(*LONG))["challenge"]


# ---- one list of what acts on a page ---------------------------------------------------
def test_the_pause_and_the_page_hold_refuse_the_same_actions():
    assert account_guard._ACTING is ac.ACTS_ON_THE_PAGE
    assert runtime_router._ACTS_ON_THE_PAGE is ac.ACTS_ON_THE_PAGE
    assert {"set_field", "paste", "type", "press_key", "act_by_ref", "commit_action"} <= set(ac.ACTS_ON_THE_PAGE)


def test_filling_and_pasting_on_a_paused_platform_are_refused(runtime):
    """set_field and paste were missing from the pause's list: on a paused platform whose page
    is no longer the verification page they went through."""
    reached, page = runtime
    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    page["url"], page["elements"] = FEED
    for action in sorted(ac.ACTS_ON_THE_PAGE):
        out = runtime_router.execute(action, {"target_ref": "e1", "text": "你好", "key": "Enter"})
        assert out["error_type"] == account_guard.REFUSED, action
    assert reached == []
    assert runtime_router.execute("snapshot", {}).get("success")        # looking is still allowed


def test_an_unreadable_address_does_not_lift_a_pause(runtime, monkeypatch):
    reached, page = runtime
    page["url"], page["elements"] = FEED
    runtime_router.execute("snapshot", {})                               # the window is on Threads
    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    monkeypatch.setattr(runtime_router, "current_address", lambda: "")   # the address bar cannot be read
    reached.clear()
    out = runtime_router.execute("act_by_ref", {"target_ref": "e1"})
    assert out["error_type"] == account_guard.REFUSED and reached == []


# ---- the owner's go-ahead does not cover what came after it -----------------------------
def test_a_warning_after_the_go_ahead_takes_the_go_ahead_back():
    account_guard.forget_all()
    account_guard.pause("facebook", "帳號安全驗證", "安全檢查", kind=account_guard.SECURITY_CHALLENGE)
    account_guard.resume("facebook")
    assert account_guard.awaiting_account_check("facebook")
    assert account_guard.pause("facebook", "平台顯示帳號警告", "你的帳號已被暫時限制")     # seen AFTER the go-ahead
    assert not account_guard.awaiting_account_check("facebook")
    assert account_guard.note_account_verified("facebook") is False       # an account check alone lifts nothing
    assert account_guard.paused("facebook")
    account_guard.forget_all()


def test_a_work_authorisation_never_lifts_a_security_pause(runtime, monkeypatch):
    """A booked post's standing authorisation, an approved reply list: neither is looked at by
    the pause. Only the owner's 「恢復」 and a fresh account check lift it."""
    reached, page = runtime
    from app.runtime import proactive

    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    page["url"], page["elements"] = FEED
    monkeypatch.setattr(proactive, "executing_routine", lambda: True)    # a booked run, authorised to post
    out = runtime_router.execute("commit_action", {"target_ref": "e1", "authorization_id": "booked"})
    assert out["error_type"] == account_guard.REFUSED and reached == []


# ---- a record that cannot be read ---------------------------------------------------------
def test_resuming_one_platform_under_an_unreadable_record_frees_only_that_one_and_checks_the_account():
    account_guard.forget_all()
    account_guard.pause("threads", "帳號安全驗證", "確認碼", kind=account_guard.SECURITY_CHALLENGE)
    path = account_guard._path()
    path.write_text("{ broken", encoding="utf-8")
    path.with_name(path.name + ".bak").write_text("{{", encoding="utf-8")
    assert account_guard.paused("threads") and account_guard.paused("facebook")
    assert account_guard.resume("facebook")
    # What Facebook was paused for is not known any more: treated as the careful case.
    assert account_guard.paused("facebook") and account_guard.awaiting_account_check("facebook")
    assert account_guard.paused("threads") and account_guard.paused("instagram")      # the others stay held
    # 2026-12-09: only the account's own bound profile lifts it - a name alone does not.
    assert account_guard.note_account_verified("facebook", "測試帳號甲") is False
    assert account_guard.note_account_verified("facebook", "測試帳號甲", by_profile=True)
    assert account_guard.paused("facebook") is None
    assert account_guard.paused("threads")
    # ... and where the account cannot be checked by its profile, the go-ahead is not taken.
    assert account_guard.resume("threads") is False and not account_guard.awaiting_account_check("threads")
    assert account_guard.resume_problem("threads") == "no_reliable_account_check"
    assert account_guard.resume("*") is False
    account_guard.forget_all()


# ---- every caller records a verification the same way -------------------------------------
@pytest.mark.parametrize("wall", ["two_factor_required", "verification_required", "security_challenge",
                                  "captcha_detected"])
def test_a_verification_met_by_the_scheduled_publisher_is_a_security_pause(wall):
    account_guard.forget_all()
    account_guard.pause_for_wall("instagram", wall, "畫面要求雙重驗證")
    assert account_guard.paused("instagram")["kind"] == account_guard.SECURITY_CHALLENGE
    # Instagram has no account check by a bound profile: the go-ahead is not taken (2026-12-09).
    assert account_guard.resume("instagram") is False
    assert account_guard.paused("instagram") and not account_guard.awaiting_account_check("instagram")
    account_guard.forget_all()
    account_guard.pause_for_wall("facebook", wall, "畫面要求雙重驗證")
    assert account_guard.paused("facebook")["kind"] == account_guard.SECURITY_CHALLENGE
    assert account_guard.resume("facebook")
    assert account_guard.paused("facebook") and account_guard.awaiting_account_check("facebook")
    account_guard.forget_all()


def test_a_warning_or_a_plain_sign_in_page_pauses_as_before():
    account_guard.forget_all()
    account_guard.pause_for_wall("facebook", "account_warning", "你的帳號已被暫時限制")
    account_guard.pause_for_wall("threads", "login_required", "")
    assert account_guard.paused("facebook")["kind"] == "warning" and account_guard.paused("threads")["kind"] == "warning"
    assert account_guard.resume("facebook") and account_guard.paused("facebook") is None
    account_guard.forget_all()


def test_the_scheduled_publisher_uses_the_one_mapping():
    import inspect

    from app.social import assignment

    src = inspect.getsource(assignment)
    assert "pause_for_wall(platform, str(out[\"pause\"])" in src
    assert "畫面要求登入或驗證" not in src


# ---- waiting for the owner to sign in is not waiting through a verification ----------------
def _waiting(monkeypatch, walls, address="https://www.threads.com/login"):
    seq = list(walls)
    monkeypatch.setattr(runtime_router, "_ensure_normal_window", lambda: {"ok": True, "handle": "9"})
    monkeypatch.setattr(runtime_router, "_owner_wall", lambda h: seq.pop(0) if seq else "")
    monkeypatch.setattr(runtime_router.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(runtime_router.time, "sleep", lambda s: None)
    monkeypatch.setattr(runtime_router, "current_address", lambda: address)
    ac.forget_all()
    account_guard.forget_all()
    return seq


def test_a_verification_wall_is_not_waited_through(monkeypatch):
    _waiting(monkeypatch, ["two_factor_required", "", ""])
    r = runtime_router.wait_for_owner_signin(timeout_s=60)
    assert not r["success"] and r["error_type"] == ac.REASON and r["waited_s"] == 0.0
    assert account_guard.paused("threads")["kind"] == account_guard.SECURITY_CHALLENGE
    assert ac.on_page("9")                                   # the window is held too
    ac.forget_all()
    account_guard.forget_all()


def test_a_sign_in_that_turns_into_a_code_page_ends_the_wait(monkeypatch):
    """The owner typed the password, the site asked for a code: the wait used to go on, and
    when the owner had typed the code the task simply continued."""
    left = _waiting(monkeypatch, ["login_required", "login_required", "two_factor_required", "", "", ""])
    r = runtime_router.wait_for_owner_signin(timeout_s=60)
    assert not r["success"] and r["error_type"] == ac.REASON
    assert left == ["", "", ""]                              # it did not go on reading until the wall was gone
    assert account_guard.paused("threads")
    ac.forget_all()
    account_guard.forget_all()


def test_a_plain_sign_in_or_a_captcha_is_still_waited_for(monkeypatch):
    _waiting(monkeypatch, ["login_required", "captcha_detected", "", ""])
    r = runtime_router.wait_for_owner_signin(timeout_s=60)
    assert r["success"] and not account_guard.all_paused()


def test_the_turn_ends_when_the_wait_met_a_verification(monkeypatch):
    from app.agent import loop
    from app.tools import results

    ctx: dict = {}
    refused = ac.refusal({"kind": ac.CODE})
    loop._note_security_challenge(ctx, "browser_wait_for_signin",
                                  results.fail(refused["error_type"], refused["error_message"]))
    assert ctx.get("account_stop") == ac.MESSAGE


# ---- what stands in a code field is never read ----------------------------------------------
class _Field:
    """An edit control as UI Automation hands it over, holding what somebody typed."""

    def __init__(self, name, value, control_type=50004):
        self.CurrentName = name
        self.CurrentControlType = control_type
        self.CurrentBoundingRectangle = SimpleNamespace(left=10, top=10, right=210, bottom=40)
        self.CurrentIsOffscreen = False
        self.CurrentAutomationId = ""
        self.CurrentIsEnabled = True
        self.CurrentHasKeyboardFocus = True
        self.CurrentIsKeyboardFocusable = True
        self.CurrentIsPassword = False
        self._value = value
        self.asked = 0

    def GetCurrentPattern(self, pattern_id):
        self.asked += 1
        raise AssertionError("the field's contents were asked for")

    def GetCurrentPropertyValue(self, prop):
        return False

    def GetRuntimeId(self):
        return [42, 1]


def test_a_page_read_never_carries_what_is_in_a_code_field(monkeypatch):
    monkeypatch.setattr(bridge, "_field_value", lambda e: e._value)
    monkeypatch.setattr(bridge, "_suggests", lambda e: False)
    code = bridge._node(_Field("確認碼", "482913"), "page:0:1")
    assert code["value"] == "" and code["verification_code"] is True
    assert "482913" not in repr(code)
    ordinary = bridge._node(_Field("姓名", "王小明"), "page:0:2")
    assert ordinary["value"] == "王小明" and "verification_code" not in ordinary


def test_the_focused_field_read_never_carries_a_code(monkeypatch):
    field = _Field("Security code", "482913")
    monkeypatch.setattr(bridge, "comtypes_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: SimpleNamespace(GetFocusedElement=lambda: field))
    monkeypatch.setattr(bridge, "_element_href", lambda e: e._value)
    got = bridge.focused_value()
    assert got["available"] and got["value"] == "" and got["verification_code"] is True
    name_field = _Field("姓名", "王小明")
    monkeypatch.setattr(bridge, "_uia", lambda: SimpleNamespace(GetFocusedElement=lambda: name_field))
    assert bridge.focused_value()["value"] == "王小明"


# ---- single keys ------------------------------------------------------------------------------
CODE_FIELD = {"password": False, "name": "確認碼", "role": "edit"}
PASSWORD_FIELD = {"password": True, "name": "密碼", "role": "edit"}
NAME_FIELD = {"password": False, "name": "姓名", "role": "edit"}


def test_no_key_enters_pastes_or_submits_a_code():
    for key in ("1", "9", "a", "Enter", "ctrl+v", "Ctrl-V", "shift+insert", "space", "backspace", "numpad5"):
        refused = credential_guard.check_key(key, field=CODE_FIELD)
        assert refused and refused["error_type"] == credential_guard.CODE_FIELD, key
    for key in ("Tab", "shift+tab", "Escape"):
        assert credential_guard.check_key(key, field=CODE_FIELD) is None, key


def test_a_password_is_not_typed_one_key_at_a_time_and_other_fields_are_untouched():
    for key in ("a", "7", "ctrl+v"):
        refused = credential_guard.check_key(key, field=PASSWORD_FIELD)
        assert refused and refused["error_type"] == credential_guard.REFUSED, key
    for key in ("a", "7", "Enter", "ctrl+v", "PageDown"):
        assert credential_guard.check_key(key, field=NAME_FIELD) is None, key
    assert credential_guard.check_key("Enter", field={"password": False, "name": "", "role": ""}) is None


def test_the_browser_and_the_desktop_send_no_key_into_a_code_field(monkeypatch):
    from app.browser import existing_browser_executor as ex
    from app.desktop import worker
    from app.desktop.drivers import keyboard

    sent = []
    monkeypatch.setattr(keyboard, "press_key", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setattr(credential_guard, "focused_field", lambda: dict(CODE_FIELD))
    for key in ("4", "Enter", "ctrl+v"):
        assert ex.press(key)["error_type"] == credential_guard.CODE_FIELD
        assert worker._press_key({"key": key})["error_type"] == credential_guard.CODE_FIELD
    assert sent == []
    monkeypatch.setattr(credential_guard, "focused_field", lambda: dict(NAME_FIELD))
    assert ex.press("Enter")["success"] and len(sent) == 1


# ---- a code that is read is not passed on -------------------------------------------------------
def test_a_verification_code_in_what_is_read_is_masked():
    for text in ("你的 Facebook 驗證碼是 123456，請勿告訴他人", "123456 是你的 Instagram 確認碼",
                 "G-482913 是您的 Google 驗證碼。", "Your verification code is 482 913.",
                 "FB-48291 is your Facebook confirmation code", "Use 48291377 as your OTP",
                 "驗證碼 5 分鐘內有效：739104", "安全碼: 12 34 56"):
        masked, count = page_privacy.redact(text)
        assert count >= 1 and not any(ch.isdigit() for ch in masked.replace("5 分鐘", "")), text


def test_ordinary_numbers_are_left_alone():
    for text in ("股票代碼 2330 今天收 1,085 元", "郵遞區號 326 桃園市楊梅區", "訂單編號 20261208001 已出貨",
                 "提醒：任何人向你索取驗證碼都是詐騙，請撥 165", "2026/12/08 14:30 的驗證碼簡訊",
                 "驗證碼已傳送到 0912-345-678", "驗證碼將於 10 分鐘後失效", "總價 1,280 萬，屋齡 12 年"):
        assert page_privacy.redact(text) == (text, 0), text


# ---- the article about codes, once more, through the whole runtime --------------------------------
def test_an_article_page_is_still_acted_on_after_these_changes(runtime):
    reached, page = runtime
    page["url"], page["elements"] = ARTICLE
    runtime_router.execute("snapshot", {})
    reached.clear()
    assert runtime_router.execute("set_field", {"target_ref": "e1", "value": "好文"}).get("success")
    assert reached == ["set_field"] and not account_guard.all_paused()
