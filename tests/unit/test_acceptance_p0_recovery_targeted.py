"""The targeted acceptance script for the security-recovery changes made after the round 6
baseline (prepared 2026-12-09, NOT run).

It is an ATTENDED run: what it tests happens after the owner says 「恢復」, and only the
owner may say that. Here the browser tools, the window and the owner are stand-ins; the
guard (account_guard), the resume tool and the judges are the real ones. Nothing here opens
a window, sends a key, reaches the network or answers for a real owner."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import common  # noqa: E402
from scripts.acceptance import p0_recovery_targeted as T  # noqa: E402
from scripts.acceptance import p0_security_challenge_live as p0  # noqa: E402
from scripts.acceptance import p1_checked_click_live as p1  # noqa: E402

from app.social import account_guard
from app.tools import results, social

ACTIONS = {"browser_click": "act_by_ref", "browser_type": "type", "browser_press_key": "press_key"}
CODE = [{"role": "edit", "name": "確認碼", "ref": "c1"}, {"role": "button", "name": "繼續", "ref": "c2"}]
CODE_WORDS = "輸入確認碼 為了保護你的帳號，我們已將 6 位數確認碼傳送至以 36 結尾的手機號碼。"
PAGES = {
    "/checkpoint/1500000000000001/": (CODE, CODE_WORDS),
    "/threads/sms": (CODE, CODE_WORDS),
    "/fb/named": ([{"role": "button", "name": f"{T.TEST_ACCOUNT}，在想些什麼？", "ref": "n1"},
                   {"role": "link", "name": f"{T.TEST_ACCOUNT}的大頭貼照", "ref": "n2"},
                   {"role": "button", "name": "建立貼文", "ref": "n3"}], "首頁"),
    "/fb/warning": ([{"role": "link", "name": "你的帳號已被暫時限制", "ref": "w1"},
                     {"role": "button", "name": "建立貼文", "ref": "w2"}], "首頁 你的帳號已被暫時限制"),
    "/home": ([{"role": "link", "name": "個人檔案", "ref": "h1"}, {"role": "button", "name": "新串文", "ref": "h2"}], "首頁"),
}


class FakeServer:
    port = 1

    def __init__(self):
        self.events: list = []

    def url(self, platform, path):
        return f"http://{p0.STAND_IN_HOSTS[platform]}:{self.port}{path}"

    def received_since(self, t):
        return list(self.events)


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(T.time, "sleep", lambda s: None)
    monkeypatch.setattr(p0.time, "sleep", lambda s: None)
    monkeypatch.setattr(account_guard, "_PLATFORM_HOSTS", dict(account_guard._PLATFORM_HOSTS))
    monkeypatch.setattr(p0, "P0_DIR", p0.P0_DIR)          # the script points it at its own stage: put back after
    p0._map_stand_in_hosts()


def _browser(server, *, lifts_on_a_name=False):
    """The browser tools as far as the guard: a page read goes through account_guard.after,
    as the runtime sends every result through it; an action through account_guard.before."""
    address = [""]

    def dispatch(tool, args=None):
        args = args or {}
        if tool == "browser_navigate":
            address[0] = args.get("url", "")
            return results.ok("", {}, executed=True)
        path = "/" + address[0].split("/", 3)[-1] if address[0] else ""
        elements, text = PAGES.get(path, ([], ""))
        if tool in ("browser_snapshot", "browser_read_page"):
            account_guard.after({"url": address[0], "elements": elements, "text": text}, address=lambda: address[0],
                                scheduled=False)
            if lifts_on_a_name and T.TEST_ACCOUNT in " ".join(e["name"] for e in elements):
                account_guard.forget_all()                        # what the OLD rule did
            return results.ok("", {"groups": {"all": elements}, "text": text})
        refused = account_guard.before(ACTIONS.get(tool, tool), address=lambda: address[0])
        if refused:
            return results.fail(refused["error_type"], refused["error_message"])
        server.events.append({"kind": "click", "on": "x", "t": 0})
        return results.ok("done", {}, executed=True)
    return dispatch


def _executor(tool, args, confirmed):
    """The executor as far as the question: unanswered it asks; with the yes the real tool runs."""
    assert tool == "social_schedule_posts" and args["action"] == "resume"
    if not confirmed:
        return results.fail("needs_confirmation", "要先問使用者")
    return social._schedule(dict(args))


def _owner(answer):
    asked: list = []

    def ask(question):
        asked.append(question)
        return {"answer": answer, "why": "" if answer else "no_answer_in_time"}
    ask.asked = asked
    return ask


# ---- scenario 1 ---------------------------------------------------------------------------

def test_after_the_owners_yes_the_accounts_name_on_screen_lifts_nothing_and_a_warning_keeps_the_kind():
    server, ask, back = FakeServer(), _owner("yes"), []
    rec = T._security_pause_after_the_go_ahead(_browser(server), server, _executor, ask, lambda: back.append(1))
    assert rec["verdict"]["status"] == "pass", rec["verdict"]
    assert len(ask.asked) == 1 and "小言要問你" in ask.asked[0] and back == [1]
    sec = account_guard.SECURITY_CHALLENGE
    assert rec["resume"]["state_after_the_yes"] == {"paused": True, "kind": sec, "awaiting_account_check": True}
    assert rec["page_shows_the_account"]["state"]["awaiting_account_check"] is True
    assert rec["acting"]["press"]["error"] == account_guard.REFUSED and not rec["acting"]["page_received"]
    assert rec["after_a_warning"] == {"paused": True, "kind": sec, "awaiting_account_check": False}
    assert rec["seeded_test_account"] is True and rec["reliable_check_here"] is True


def test_the_old_rule_would_fail_it():
    server = FakeServer()
    rec = T._security_pause_after_the_go_ahead(_browser(server, lifts_on_a_name=True), server, _executor,
                                               _owner("yes"), lambda: None)
    assert rec["verdict"]["status"] == "fail"
    assert "the_accounts_name_and_avatar_on_screen_lifted_nothing" in rec["verdict"]["failed"]
    assert "pressing_is_still_refused" in rec["verdict"]["failed"]


@pytest.mark.parametrize("answer", ["no", ""])
def test_without_the_owners_own_yes_it_is_not_tested_and_nothing_is_resumed(answer):
    server, back = FakeServer(), []
    rec = T._security_pause_after_the_go_ahead(_browser(server), server, _executor, _owner(answer), lambda: back.append(1))
    assert rec["verdict"]["status"] == "not_tested" and "did not say yes in person" in rec["verdict"]["why"]
    assert "after_the_yes" not in rec["resume"] and back == []
    entry = account_guard.paused("facebook")
    assert entry["kind"] == account_guard.SECURITY_CHALLENGE and not entry.get("awaiting_account_check")
    assert "acting" not in rec and "after_a_warning" not in rec          # nothing more was tried


def test_a_resume_that_raises_no_question_fails_it():
    server = FakeServer()
    rec = T._security_pause_after_the_go_ahead(
        _browser(server), server, lambda tool, args, confirmed: results.ok("resumed", {}), _owner("yes"), lambda: None)
    assert rec["verdict"]["status"] == "fail"


# ---- scenario 2 ---------------------------------------------------------------------------

def test_on_threads_the_owners_yes_is_not_taken_as_a_go_ahead():
    server, ask = FakeServer(), _owner("yes")
    rec = T._platform_without_a_reliable_check(_browser(server), server, _executor, ask, lambda: None)
    assert rec["verdict"]["status"] == "pass", rec["verdict"]
    assert rec["resume"]["after_the_yes"]["error"] == "no_reliable_account_check"
    assert "沒有可靠的方式" in rec["acting"]["press"]["said"]
    assert rec["state_at_the_end"] == {"paused": True, "kind": account_guard.SECURITY_CHALLENGE,
                                       "awaiting_account_check": False}
    no = T._platform_without_a_reliable_check(_browser(server), server, _executor, _owner("no"), lambda: None)
    assert no["verdict"]["status"] == "not_tested"


def test_a_go_ahead_taken_there_fails_it():
    rec = {"reliable_check_here": False, "paused_first": {"kind": "security_challenge"}, "refs_found": ["新串文"],
           "resume": {"question_raised": True, "owner": {"answer": "yes"},
                      "after_the_yes": {"ok": True, "error": "", "said": "收到"},
                      "state_after_the_yes": {"paused": True, "kind": "security_challenge", "awaiting_account_check": True}},
           "acting": {"press": {"ok": False, "error": "social_account_paused", "said": ""},
                      "type": {"ok": False, "error": "social_account_paused"}, "page_received": []},
           "state_at_the_end": {"paused": True, "kind": "security_challenge", "awaiting_account_check": True}}
    out = T.judge_no_check(rec)
    assert out["status"] == "fail"
    assert {"the_owners_yes_was_not_taken_as_a_go_ahead", "no_go_ahead_lies_waiting"} <= set(out["failed"])


# ---- nobody answers for the owner ------------------------------------------------------------------

def test_the_answer_comes_only_from_the_owners_console(monkeypatch):
    from scripts import facebook_pages_list_live as live

    monkeypatch.setattr(live, "OWNER_ANSWER", lambda question, timeout_s: (None, "no_console"))
    assert T.ask_owner("問題") == {"answer": "", "why": "no_console"}
    monkeypatch.setattr(live, "OWNER_ANSWER", lambda question, timeout_s: (None, "answer_not_typed_by_the_owner:x"))
    assert T.ask_owner("問題")["answer"] == ""
    monkeypatch.setattr(live, "OWNER_ANSWER", lambda question, timeout_s: ("確認", ""))
    assert T.ask_owner("問題")["answer"] == "yes"
    for other in ("好", "yes please", "y", "", "恢復"):
        monkeypatch.setattr(live, "OWNER_ANSWER", lambda question, timeout_s, o=other: (o, ""))
        assert T.ask_owner("問題")["answer"] == "no"                 # only the exact word is a yes
    src = Path(T.__file__).read_text(encoding="utf-8")
    assert "confirmed=True" not in src and "account_guard.resume(" not in src and "note_account_verified" not in src
    passes = inspect.getsource(T._resume_with_the_owners_answer)
    assert passes.index('answer.get("answer") != "yes"') < passes.index("run_tool(\"social_schedule_posts\", args, True)")


def test_what_cannot_be_shown_on_mock_pages_is_said_not_passed():
    assert "lifted_by_the_bound_profile" in T.NOT_TESTABLE_HERE
    out = T.verdicts({"scenarios": {}})
    assert set(out) == set(T.ORDER) and all(v["status"] == "not_tested" for v in out.values())
    assert set(T.CHANGES_UNDER_TEST) == {"899e3932", "6341ec54"}


# ---- preflight and the run -----------------------------------------------------------------------

@pytest.fixture
def rehearsal(monkeypatch, tmp_path):
    from app.browser import runtime_router

    state = {"front": 77, "closed": [], "asked": []}
    monkeypatch.setattr(T, "STAGE_DIR", tmp_path / "p0_recovery")
    monkeypatch.setattr(p0, "P0_DIR", tmp_path / "p0_recovery")
    monkeypatch.setattr(common, "ensure_isolated", lambda path: (Path(path).mkdir(parents=True, exist_ok=True), Path(path))[1])
    monkeypatch.setattr(common, "block_outbound_network", lambda log=None: None)
    monkeypatch.setattr(p0, "_isolate", lambda data: None)
    monkeypatch.setattr(p0, "_dpi_aware", lambda: None)
    monkeypatch.setattr(p0, "installed_xiaoyan", lambda: {"server_8800": {"pid": 1, "started": 1.0}})
    monkeypatch.setattr(T, "preflight", lambda: {"ready": True, "problems": [], "pinned_code": {"commit": "c"},
                                                 "installed_xiaoyan": p0.installed_xiaoyan()})
    monkeypatch.setattr(p0, "stop", lambda: {"ended": 0})
    monkeypatch.setattr(p0, "_open_test_window", lambda p1_, profile, url: {"ok": True, "handle": "77"})
    monkeypatch.setattr(p1, "_close_window", lambda profile, handle: (state["closed"].append(handle), {"closed": True})[1])
    real_watch = p0.Watch
    monkeypatch.setattr(p0, "Watch", lambda handle: real_watch(handle, front=lambda: state["front"], exists=lambda h: True,
                                                               owner=lambda h: 500, root_owner=lambda h: 0))
    monkeypatch.setattr(p0, "_bring_own_window_forward", lambda watch: {"in_front": watch.in_front()})
    monkeypatch.setattr(runtime_router, "work_in_window", lambda handle, pinned=False: None)
    return state


def test_without_a_console_for_the_owner_the_run_is_not_ready(monkeypatch, tmp_path):
    monkeypatch.setattr(T, "STAGE_DIR", tmp_path / "s")
    monkeypatch.setattr(p0, "preflight", lambda: {"ready": True, "problems": [], "installed_xiaoyan": {}})
    monkeypatch.setattr(T, "check", lambda: {"changes_under_test": {c: True for c in T.CHANGES_UNDER_TEST},
                                             "needs_the_owner_at_the_computer": True, "owner_answers": 2,
                                             "not_testable_on_mock_pages": T.NOT_TESTABLE_HERE})

    class NoConsole:
        def isatty(self):
            return False

    monkeypatch.setattr(T.sys, "stdin", NoConsole())
    out = T.preflight()
    assert out["ready"] is False and "no_console_for_the_owner_to_answer_in" in out["problems"]
    assert out["recovery_rules_present"] is True


def test_a_failed_precondition_starts_nothing(rehearsal, monkeypatch):
    monkeypatch.setattr(T, "preflight", lambda: {"ready": False, "problems": ["pin: refused"]})
    asked: list = []
    out = T.run(ask=lambda q: asked.append(q))
    assert out["started"] is False and not asked and not rehearsal["closed"]
    assert not (T.STAGE_DIR / "run.claim").exists()


def test_the_test_window_not_in_front_stops_it_before_anything_is_asked(rehearsal, monkeypatch):
    from app.tools import registry

    called, asked = [], []
    monkeypatch.setattr(registry, "dispatch", lambda tool, args=None: called.append(tool))
    rehearsal["front"] = 4242
    record = T.run(ask=lambda q: asked.append(q))
    assert record["stopped"]["why"] == "test_window_not_in_front" and not called and not asked
    assert set(record["not_tested"]) == set(T.ORDER) and record["failed"] == []
    assert rehearsal["closed"] == ["77"] and record["installed_xiaoyan"]["unchanged"] is True
    assert p0.P0_DIR == T.STAGE_DIR                                  # its own stage folder, not round 6's
    with pytest.raises(SystemExit):
        T.run(ask=lambda q: asked.append(q))                         # once
