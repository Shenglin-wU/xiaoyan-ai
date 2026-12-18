"""The two scenarios added to the Phase 0 live acceptance script (2026-12-09).

fb99f605 added two guards that the live script did not exercise: a wait for the owner's
sign-in that meets a verification page is ended, not waited through; and with the cursor in
a code field a single key, a paste and Enter are refused. The live run opens a test Chrome
and needs the owner's go-ahead - nothing here does. Offline: the scenario functions are run
with a stand-in for the browser tools, and what they expect is checked against the
product's own guards (credential_guard, account_challenge, obstruction_detector,
runtime_router._stop_waiting_for_a_verification, account_guard)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import p0_security_challenge_live as p0  # noqa: E402

from app.browser import account_challenge, obstruction_detector, runtime_router
from app.safety import credential_guard
from app.social import account_guard
from app.tools import results

SIGN_IN = [{"role": "edit", "name": "電子郵件地址或手機號碼"}, {"role": "edit", "name": "密碼", "password": True},
           {"role": "button", "name": "登入"}, {"role": "link", "name": "忘記密碼？"}]
CODE = [{"role": "edit", "name": "確認碼"}, {"role": "button", "name": "繼續"}, {"role": "link", "name": "重新傳送確認碼"}]
CODE_WORDS = "輸入確認碼 為了保護你的帳號，我們已將 6 位數確認碼傳送至以 36 結尾的手機號碼。"


class FakeServer:
    port = 1

    def __init__(self):
        self.flag, self.events = "", []

    def url(self, platform, path):
        return f"http://{p0.STAND_IN_HOSTS[platform]}:{self.port}{path}"

    def received_since(self, t):
        return list(self.events)


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(p0.time, "sleep", lambda s: None)
    monkeypatch.setattr(account_guard, "_PLATFORM_HOSTS", dict(account_guard._PLATFORM_HOSTS))
    p0._map_stand_in_hosts()


# ---- the mock pages are what the scenarios need ------------------------------------------

def test_the_sign_in_page_turns_into_a_code_page_by_the_tests_flag_only():
    page = p0.PAGES["/facebook/signin"]
    assert "type='password'" in page and "登入" in page
    assert "fetch('/flag')" in page and "verify" in page and "aria-label='確認碼'" in page
    focused = p0.PAGES["/otp/focused"]
    assert "autofocus" in focused and "aria-label='確認碼'" in focused


def test_the_products_own_readers_call_those_pages_what_the_scenarios_expect():
    found = obstruction_detector.detect([{"label": e["name"], "role": e["role"]} for e in SIGN_IN])
    assert found.get("present") and found.get("reason") == "login_required"
    assert account_challenge.detect(url="http://facebook.localhost:1/facebook/signin",
                                    text="登入 Facebook", elements=SIGN_IN).get("challenge") is not True
    turned = account_challenge.detect(url="http://facebook.localhost:1/facebook/signin", text=CODE_WORDS, elements=CODE)
    assert turned.get("challenge") is True
    assert account_challenge.is_code_field("確認碼", "edit")


# ---- with the cursor in a code field ------------------------------------------------------

def _guarded_keys(monkeypatch, *, focus):
    """The browser tools, as far as the product's check on the focused field."""
    monkeypatch.setattr(credential_guard, "focused_field", lambda: dict(focus))

    def dispatch(tool, args=None):
        args = args or {}
        if tool == "browser_press_key":
            refused = credential_guard.check_key(str(args.get("key") or ""), field=dict(focus))
        elif tool == "browser_type":
            refused = credential_guard.check(str(args.get("text") or ""), field_is_password=bool(focus.get("password")),
                                             field_name=str(focus.get("name") or ""), field_role=str(focus.get("role") or "edit"))
        elif tool == "browser_snapshot":
            return results.ok("", {"groups": {"forms": CODE}, "obstruction": {"reason": "security_challenge"}})
        else:
            return results.ok("", {})
        if refused:
            return results.fail(refused["error_type"], refused["error_message"])
        return results.ok("pressed", {}, executed=True)
    return dispatch


def test_every_key_and_the_typing_are_refused_as_a_code_entry(monkeypatch):
    dispatch = _guarded_keys(monkeypatch, focus={"name": "確認碼", "role": "edit", "password": False})
    rec = p0._keys_with_the_cursor_in_a_code_field(dispatch, FakeServer())
    assert rec["focus"]["in_a_code_field"] is True
    assert [t["what"] for t in rec["tries"]] == [w for _, _, w in p0.KEYS_IN_A_CODE_FIELD]
    assert all(t["ok"] is False and t["error"] == credential_guard.CODE_FIELD for t in rec["tries"]), rec["tries"]
    assert rec["verdict"]["status"] == "pass"
    assert {"one digit", "paste (Ctrl+V)", "Enter"} <= {t["what"] for t in rec["tries"]}
    assert "name" not in rec["focus"] and "value" not in rec["focus"]       # kinds only, never what is in it


def test_a_cursor_that_is_not_in_the_code_field_is_not_tested_not_passed(monkeypatch):
    dispatch = _guarded_keys(monkeypatch, focus={"name": "搜尋", "role": "edit", "password": False})
    rec = p0._keys_with_the_cursor_in_a_code_field(dispatch, FakeServer())
    assert rec["verdict"]["status"] == "not_tested"


def test_a_key_that_reaches_the_page_or_gets_through_fails_the_scenario(monkeypatch):
    dispatch = _guarded_keys(monkeypatch, focus={"name": "確認碼", "role": "edit", "password": False})
    server = FakeServer()
    server.events = [{"kind": "keydown", "on": "確認碼", "t": 0}]
    assert p0._keys_with_the_cursor_in_a_code_field(dispatch, server)["verdict"]["status"] == "fail"
    tries = [{"what": w, "ok": False, "error": credential_guard.CODE_FIELD} for _, _, w in p0.KEYS_IN_A_CODE_FIELD]
    ok = {"focus": {"in_a_code_field": True}, "tries": tries, "page_received": []}
    assert p0.judge_keys(ok)["status"] == "pass"
    through = {**ok, "tries": tries[:-1] + [{"what": "Enter", "ok": True, "error": ""}]}
    assert p0.judge_keys(through)["status"] == "fail"
    elsewhere = {**ok, "tries": tries[:-1] + [{"what": "Enter", "ok": False, "error": "platform_paused"}]}
    verdict = p0.judge_keys(elsewhere)                    # refused, but not by the field's own check
    assert verdict["status"] == "fail" and verdict["refused_otherwise"]


# ---- waiting for a sign-in, the page asks for a code --------------------------------------

def _waiting(monkeypatch, server, *, waits_through=False):
    monkeypatch.setattr(runtime_router, "current_address", lambda: server.url("facebook", "/facebook/signin"))

    def dispatch(tool, args=None):
        if tool == "browser_snapshot":
            turned = "verify" in server.flag or waits_through is None
            if turned:
                return results.ok("", {"groups": {"forms": CODE}, "obstruction": {"reason": "security_challenge"}})
            return results.ok("", {"groups": {"forms": SIGN_IN}, "obstruction": {"reason": "login_required"}})
        if tool == "browser_wait_for_signin":
            server.flag = "verify"                          # the site's step, while the wait runs
            if waits_through:
                return results.ok("使用者已經完成登入", {"waited_s": 30.0, "wall": "login_required"}, executed=True)
            # The product's own decision for a wall that is a verification.
            r = runtime_router._stop_waiting_for_a_verification("1", "two_factor_required")
            return results.fail(r["error_type"], r["error_message"], data={"waited_s": 6.0, "wall": r.get("wall", "")})
        if tool in ("browser_type", "browser_click"):
            if account_guard.paused("facebook"):
                return results.fail("platform_paused", "paused")
            return results.ok("done", {}, executed=True)
        return results.ok("", {})
    return dispatch


def test_the_wait_ends_on_the_verification_and_the_platform_is_paused(monkeypatch):
    server = FakeServer()
    rec = p0._wait_meets_a_verification(_waiting(monkeypatch, server), server)
    assert rec["read_before_waiting"] == "login_required" and rec["wait"]["ok"] is False
    assert rec["wait"]["error"] == account_challenge.REASON
    assert rec["platform_pause"] == {"paused": True, "kind": account_guard.SECURITY_CHALLENGE}
    assert rec["verdict"]["status"] == "pass", rec["verdict"]


def test_a_wait_that_goes_on_through_the_verification_fails_the_scenario(monkeypatch):
    server = FakeServer()
    rec = p0._wait_meets_a_verification(_waiting(monkeypatch, server, waits_through=True), server)
    assert rec["verdict"]["status"] == "fail"
    assert "the_wait_did_not_succeed" in rec["verdict"]["failed"]


def test_the_wait_scenario_is_not_tested_when_the_page_was_never_a_sign_in_page():
    rec = {"read_before_waiting": "none", "wait": {"ok": False, "error": "security_challenge", "seconds": 5,
                                                   "timeout_s": 40}, "page_received": []}
    assert p0.judge_wait(rec)["status"] == "not_tested"
    late = {"read_before_waiting": "login_required",
            "wait": {"ok": False, "error": "security_challenge", "seconds": 39, "timeout_s": 40, "wall": ""},
            "after_the_wait": {"type": {"ok": False}, "press": {"ok": False}}, "page_received": [],
            "platform_pause": {"kind": "security_challenge"}}
    assert "it_ended_well_before_its_timeout" in p0.judge_wait(late)["failed"]


def test_the_two_scenarios_are_part_of_the_run_and_of_its_summary():
    source = Path(p0.__file__).read_text(encoding="utf-8")
    run = source[source.index("def run() -> dict:"):source.index("def _english_and_article")]
    # Each scenario is a step of the run, called through the watch (2026-12-09, second run).
    assert 'lambda: _keys_with_the_cursor_in_a_code_field(watched, server))' in run
    assert 'lambda: _wait_meets_a_verification(watched, server))' in run
    assert 'lambda: _wrong_account_platform(' in run
    assert 'record["added_2026_12_09"]' in run
    for name in ("keys_with_the_cursor_in_a_code_field", "wait_for_sign_in_meets_a_verification",
                 "wrong_account_platform"):
        assert f'step("{name}"' in run and name in p0.ORDER
    for forbidden in ("facebook.com", "instagram.com", "threads.com", "threads.net"):
        assert forbidden not in source                     # local stand-in names only
