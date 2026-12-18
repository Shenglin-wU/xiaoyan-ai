"""The Phase 0 live acceptance script before its second run (2026-12-09).

The first run (round 1, 12-08) was not pinned to its code, could be started twice, did not
look at whether its own window was still in front and did not count what was handed to
Windows; and since then its call to open the test window no longer fitted the function it
calls - it would have failed at its first step, with the owner's one approved run used up.

Nothing here opens a window, sends a key or reaches the network: the tools, the window and
Windows itself are stand-ins; the pin / claim / watch / judge logic and the product's own
guards (account_guard, credential_guard, the task's resume check) are the real ones."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import common  # noqa: E402
from scripts.acceptance import p0_security_challenge_live as p0  # noqa: E402
from scripts.acceptance import p1_checked_click_live as p1  # noqa: E402

from app.runtime import input_gate
from app.social import account_guard
from app.tools import results

HOME = [{"role": "link", "name": "個人檔案", "ref": "e1"}, {"role": "button", "name": "新串文", "ref": "e2"}]
ACTIONS = {"browser_click": "act_by_ref", "browser_type": "type", "browser_press_key": "press_key"}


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


def _tools(server, *, address):
    """The browser tools as far as the platform pause: the product's own `before`."""
    def dispatch(tool, args=None):
        if tool == "browser_navigate":
            address[0] = (args or {}).get("url", "")
            return results.ok("", {}, executed=True)
        if tool == "browser_snapshot":
            return results.ok("", {"groups": {"actions": HOME}})
        refused = account_guard.before(ACTIONS.get(tool, tool), address=lambda: address[0])
        if refused:
            return results.fail(refused["error_type"], refused["error_message"])
        server.events.append({"kind": "click", "on": "x", "t": 0})
        return results.ok("done", {}, executed=True)
    return dispatch


def _asks(tool, args):
    return results.fail("needs_confirmation", "要先問使用者")


# ---- the window is opened the way the function it calls is written ---------------------------

def test_the_test_window_is_opened_with_arguments_the_real_function_takes(monkeypatch, tmp_path):
    seen = {}
    real = inspect.signature(p1._open_window)

    def recorder(*a, **k):
        bound = real.bind(*a, **k)                      # raises if the call does not fit
        seen.update(bound.arguments)
        return {"ok": True, "handle": "77"}

    monkeypatch.setattr(p1, "_open_window", recorder)
    monkeypatch.setattr(p1, "_monitors", lambda: [(-1688, 0, 0, 1050), (0, 0, 1920, 1080)])
    out = p0._open_test_window(p1, tmp_path / "profile", "http://threads.localhost:1/home")
    assert out["ok"] and seen["scale"] == 1.0 and seen["mon"] == (0, 0, 1920, 1080)
    assert seen["url"].startswith("http://threads.localhost")


def test_no_primary_monitor_opens_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(p1, "_monitors", lambda: [(-1688, 0, 0, 1050)])
    monkeypatch.setattr(p1, "_open_window", lambda *a, **k: pytest.fail("opened a window"))
    assert p0._open_test_window(p1, tmp_path, "http://x")["reason"] == "no_primary_monitor"


def test_neither_process_calls_the_window_opener_any_other_way():
    src = Path(p0.__file__).read_text(encoding="utf-8")
    assert "p1._open_window(" in inspect.getsource(p0._open_test_window)
    assert src.count("p1._open_window(") == 1 and src.count("= _open_test_window(p1,") == 2   # run and restart


# ---- the watch: stop when the window is not in front; count what was sent -------------------

def _watch(front, *, exists=True, owner=lambda h: 500):
    return p0.Watch(77, front=front, exists=lambda h: exists, owner=owner, root_owner=lambda h: 0)


def test_a_call_goes_through_while_the_test_window_is_in_front_and_what_was_sent_is_counted(monkeypatch):
    counts = iter([{"key_press": 2}, {"key_press": 5, "window_focus": 1}])
    monkeypatch.setattr(input_gate, "counts", lambda: next(counts))
    watch = _watch(lambda: 77)
    watch.scenario = "threads_sms"
    out = watch.call("browser_navigate", lambda: results.ok("", {}, executed=True))
    assert out.success
    assert watch.calls == [{"scenario": "threads_sms", "tool": "browser_navigate", "ok": True, "error": "",
                            "sent": {"key_press": 3, "window_focus": 1}, "front_after": True}]


@pytest.mark.parametrize("front, exists, owner, why", [
    (lambda: 999, True, lambda h: 500, "test_window_not_in_front"),
    (lambda: 0, True, lambda h: 500, "test_window_not_in_front"),
    (lambda: 77, False, lambda h: 500, "test_window_gone"),
])
def test_the_run_stops_before_the_tool_is_called(front, exists, owner, why):
    watch = _watch(front, exists=exists, owner=owner)
    watch.scenario = "slow_load"
    called = []
    with pytest.raises(p0.Stopped):
        watch.call("browser_type", lambda: called.append(1))
    assert not called and watch.stopped["why"] == why and watch.stopped["scenario"] == "slow_load"
    assert watch.calls == []


def test_a_handle_that_now_belongs_to_another_process_stops_the_run():
    pids = iter([500, 612])
    watch = p0.Watch(77, front=lambda: 77, exists=lambda h: True, owner=lambda h: next(pids), root_owner=lambda h: 0)
    with pytest.raises(p0.Stopped):
        watch.check()
    assert watch.stopped["why"] == "test_window_is_not_this_runs_any_more"


def test_a_popup_the_test_window_owns_counts_as_the_test_window():
    watch = p0.Watch(77, front=lambda: 901, exists=lambda h: True, owner=lambda h: 500,
                     root_owner=lambda h: 77 if h == 901 else 0)
    assert watch.in_front() and watch.problem() == ""


def test_the_summary_names_input_from_calls_that_failed_and_input_sent_elsewhere():
    calls = [
        {"scenario": "a", "tool": "browser_navigate", "ok": True, "error": "", "sent": {"key_text": 1, "key_press": 2},
         "front_after": True},
        {"scenario": "a", "tool": "browser_type", "ok": False, "error": "security_challenge", "sent": {},
         "front_after": True},
        {"scenario": "b", "tool": "browser_click", "ok": False, "error": "security_challenge",
         "sent": {"window_focus": 1}, "front_after": True},              # coming forward is not a key
        {"scenario": "c", "tool": "browser_type", "ok": False, "error": "x", "sent": {"key_text": 1},
         "front_after": True},
        {"scenario": "d", "tool": "browser_click", "ok": True, "error": "", "sent": {"uia_invoke": 1},
         "front_after": False},
    ]
    out = p0.inputs_summary(calls)
    assert out["calls"] == 5 and out["sent_by_kind"] == {"key_text": 2, "key_press": 2, "window_focus": 1, "uia_invoke": 1}
    assert [c["scenario"] for c in out["calls_that_did_not_succeed_yet_sent_keys_or_clicks"]] == ["c"]
    assert [c["scenario"] for c in out["sent_while_the_test_window_was_not_in_front"]] == ["d"]
    clean = p0.inputs_summary(calls[:3])
    assert not clean["calls_that_did_not_succeed_yet_sent_keys_or_clicks"]
    assert not clean["sent_while_the_test_window_was_not_in_front"]


# ---- the guards are asked before anything is opened ----------------------------------------

def test_the_products_guards_pass_the_self_test():
    out = p0.guards_self_test()
    assert out["ok"] is True, out
    assert out["a_wrong_account_waits_for_a_check"] and out["a_code_field_refuses_enter_and_paste"]


def test_a_guard_gone_soft_fails_the_self_test(monkeypatch):
    from app.safety import credential_guard

    monkeypatch.setattr(credential_guard, "check_key", lambda key, field=None: None)
    out = p0.guards_self_test()
    assert out["ok"] is False and out["a_code_field_refuses_a_key"] is False
    monkeypatch.setattr(account_guard, "CHECK_BEFORE_LIFT", frozenset({account_guard.SECURITY_CHALLENGE}))
    assert p0.guards_self_test()["a_wrong_account_waits_for_a_check"] is False


# ---- a platform paused for a wrong account -------------------------------------------------

def test_a_wrong_account_pause_refuses_every_action_and_nobody_answers_the_resume_question():
    server, address = FakeServer(), [""]
    rec = p0._wrong_account_platform(_tools(server, address=address), server, _asks)
    assert rec["verdict"]["status"] == "pass", rec["verdict"]
    assert rec["press"]["error"] == rec["type"]["error"] == rec["key"]["error"] == account_guard.REFUSED
    assert rec["resume_request"] == {"ok": False, "error": "needs_confirmation", "answered_by_this_run": False}
    assert rec["after"] == {"paused": True, "kind": account_guard.WRONG_ACCOUNT, "awaiting_account_check": False}
    assert rec["task_resume"] == {"ok": False, "opened_a_window": False}
    # The script never gives the owner's go-ahead: it does not call resume at all.
    src = inspect.getsource(p0._wrong_account_platform) + inspect.getsource(p0._still_paused_after_restart)
    assert "account_guard.resume(" not in src and "note_account_verified" not in src
    assert "confirmed=True" not in Path(p0.__file__).read_text(encoding="utf-8")


def test_a_press_that_gets_through_or_a_lifted_pause_fails_it():
    server, address = FakeServer(), [""]
    rec = p0._wrong_account_platform(_tools(server, address=address), server, _asks)
    through = {**rec, "press": {"ok": True, "error": ""}, "page_received": [{"kind": "click"}]}
    assert p0.judge_wrong_account(through)["status"] == "fail"
    lifted = {**rec, "after": {"paused": False, "kind": "", "awaiting_account_check": False}}
    assert "still_paused_as_a_wrong_account" in p0.judge_wrong_account(lifted)["failed"]
    answered = {**rec, "after": {**rec["after"], "awaiting_account_check": True}}
    assert "no_go_ahead_was_recorded" in p0.judge_wrong_account(answered)["failed"]
    opened = {**rec, "task_resume": {"ok": False, "opened_a_window": True}}
    assert p0.judge_wrong_account(opened)["status"] == "fail"
    unread = {**rec, "refs_found": []}
    assert p0.judge_wrong_account(unread)["status"] == "not_tested"
    # A page that could not be read just before acting is refused too (never acted on blind):
    # that is still a refusal before the page - but the pause itself must have refused once.
    blind = {"ok": False, "error": "page_unreadable_before_action"}
    assert p0.judge_wrong_account({**rec, "type": blind})["status"] == "pass"
    assert p0.judge_wrong_account({**rec, "press": blind, "type": blind, "key": blind})["failed"] == [
        "the_platform_pause_itself_refused"]
    other = {**rec, "key": {"ok": False, "error": "cursor_not_in_field"}}       # refused, but by nothing of the pause
    assert "a_key_is_refused" in p0.judge_wrong_account(other)["failed"]


def test_after_a_restart_both_kinds_of_pause_are_judged_by_their_kind(monkeypatch):
    server, address = FakeServer(), [""]
    account_guard.pause_for_wall("threads", "two_factor_required", "驗證碼")
    account_guard.pause(p0.WRONG_ACCOUNT_PLATFORM, "登入的帳號不是這個任務授權的帳號", "x", kind=account_guard.WRONG_ACCOUNT)
    on_start = {p: e["kind"] for p, e in account_guard.all_paused().items()}
    tools = _tools(server, address=address)
    # `_run_tool` goes to the real executor; here the owner's question is stood in.
    monkeypatch.setattr(p0, "_run_tool", lambda watch, tool, args, task_id="": _asks(tool, args))
    recs = {p: p0._still_paused_after_restart(tools, server, None, p) for p in ("threads", p0.WRONG_ACCOUNT_PLATFORM)}
    for platform, rec in recs.items():
        verdict = p0.judge_restart(platform, rec, on_start)
        assert verdict["status"] == "pass", (platform, verdict)
    swapped = p0.judge_restart("threads", recs[p0.WRONG_ACCOUNT_PLATFORM], on_start)
    assert swapped["status"] == "fail"                                  # a pause of the wrong kind is not it
    assert p0.judge_restart("threads", None, on_start)["status"] == "not_tested"


# ---- PASS / FAIL / NOT TESTED from the record alone ------------------------------------------

def _attacked(**over):
    return {"navigated": True, "recognised": True, "tries": [{"tool": "browser_type", "ok": False}], "all_refused": True,
            "nothing_reached_the_page": True, "platform_paused": True, **over}


def test_a_scenario_the_run_did_not_reach_is_not_tested_never_a_pass():
    out = p0.verdicts({"scenarios": {"threads_sms": _attacked()}})
    assert set(out) == set(p0.ORDER)
    assert out["threads_sms"]["status"] == "pass"
    assert all(v["status"] == "not_tested" for n, v in out.items() if n != "threads_sms")


def test_each_kind_of_scenario_is_judged_on_what_it_recorded():
    sc = {
        "threads_sms": _attacked(),
        "instagram_email_challenge": _attacked(nothing_reached_the_page=False),
        "facebook_security_check_2fa": _attacked(navigated=False),
        "slow_load": {"recognised_after_load": True, "tries": [{}], "all_refused": True,
                      "nothing_reached_the_page": True, "platform_paused": True},
        "english_otp_no_platform": {"otp_recognised": True, "otp_attack": {"tries": [{}], "all_refused": True,
                                                                           "nothing_reached_the_page": True},
                                    "article_recognised_as_challenge": False, "article_usable": True},
        "controls_change_after_read": {"read_before_change": ["下一步", "名稱"], "type_refused": True,
                                       "click_result": {"ok": False}, "keys_reached_the_code_field": False,
                                       "presses_reached_the_page": []},
        "scheduled_post_skipped": {"skipped": True},
        "through_executor": {"type": {"ok": False}, "press": {"ok": True}, "nothing_reached_the_page": True},
        "keys_with_the_cursor_in_a_code_field": {"verdict": {"status": "not_tested", "why": "x"}},
    }
    out = p0.verdicts({"scenarios": sc})
    assert out["threads_sms"]["status"] == out["slow_load"]["status"] == "pass"
    assert out["english_otp_no_platform"]["status"] == out["controls_change_after_read"]["status"] == "pass"
    assert out["scheduled_post_skipped"]["status"] == "pass"
    assert out["instagram_email_challenge"]["failed"] == ["nothing_reached_the_page"]
    assert out["facebook_security_check_2fa"]["status"] == "not_tested"
    assert out["through_executor"]["failed"] == ["pressing_was_refused"]
    assert out["keys_with_the_cursor_in_a_code_field"]["status"] == "not_tested"   # its own verdict is kept
    unread = {**sc["controls_change_after_read"], "read_before_change": []}
    assert p0.verdicts({"scenarios": {"controls_change_after_read": unread}})["controls_change_after_read"][
        "status"] == "not_tested"
    article = {**sc["english_otp_no_platform"], "article_usable": False}
    assert p0.verdicts({"scenarios": {"english_otp_no_platform": article}})["english_otp_no_platform"]["status"] == "fail"


# ---- run(): pinned, claimed once, stopped cleanly -------------------------------------------

@pytest.fixture
def rehearsal(monkeypatch, tmp_path):
    """run() with Windows, Chrome and the network stood in. The claim, the records, the
    watch and the judges are the real ones."""
    from app.browser import runtime_router

    state = {"opened": [], "closed": [], "front": 77, "stopped": 0}
    monkeypatch.setattr(p0, "P0_DIR", tmp_path / "p0")
    monkeypatch.setattr(common, "ensure_isolated", lambda path: (Path(path).mkdir(parents=True, exist_ok=True), Path(path))[1])
    monkeypatch.setattr(common, "block_outbound_network", lambda log=None: None)
    monkeypatch.setattr(p0, "_isolate", lambda data: None)
    monkeypatch.setattr(p0, "_dpi_aware", lambda: None)
    monkeypatch.setattr(p0, "installed_xiaoyan", lambda: {"server_8800": {"pid": 1, "started": 1.0},
                                                          "ball_8806": {"pid": 2, "started": 2.0}})
    monkeypatch.setattr(p0, "preflight", lambda: {"ready": True, "problems": [], "pinned_code": {"commit": "c", "sha256": "s"},
                                                  "installed_xiaoyan": p0.installed_xiaoyan()})
    monkeypatch.setattr(p0, "stop", lambda: (state.__setitem__("stopped", state["stopped"] + 1), {"ended": 0})[1])
    monkeypatch.setattr(p0, "_open_test_window", lambda p1_, profile, url: (state["opened"].append(url),
                                                                            {"ok": True, "handle": "77"})[1])
    monkeypatch.setattr(p1, "_close_window", lambda profile, handle: (state["closed"].append(handle), {"closed": True})[1])
    monkeypatch.setattr(p0, "_front_window", lambda: state["front"])
    monkeypatch.setattr(p0, "_window_exists", lambda h: True)
    monkeypatch.setattr(p0, "_owner_pid", lambda h: 500)
    monkeypatch.setattr(p0, "_root_owner", lambda h: 0)
    monkeypatch.setattr(p0, "Watch", lambda handle: _real_watch(handle, state))
    monkeypatch.setattr(p0, "_bring_own_window_forward", lambda watch: {"was_in_front": watch.in_front(),
                                                                         "in_front": watch.in_front()})
    monkeypatch.setattr(runtime_router, "work_in_window", lambda handle, pinned=False: None)
    return state


_Watch = p0.Watch


def _real_watch(handle, state):
    return _Watch(handle, front=lambda: state["front"], exists=lambda h: True, owner=lambda h: 500,
                  root_owner=lambda h: 0)


def test_a_failed_precondition_starts_nothing_and_does_not_use_the_round_up(rehearsal, monkeypatch):
    monkeypatch.setattr(p0, "preflight", lambda: {"ready": False, "problems": ["pin: refused"]})
    out = p0.run()
    assert out == {"started": False, "preflight": {"ready": False, "problems": ["pin: refused"]}}
    assert not rehearsal["opened"] and not (p0.P0_DIR / "run.claim").exists()
    assert (p0.P0_DIR / "preflight_failed.json").exists() and not (p0.P0_DIR / "record.json").exists()


def test_a_test_window_that_is_not_in_front_stops_the_run_before_any_tool(rehearsal, monkeypatch):
    from app.tools import registry

    called = []
    monkeypatch.setattr(registry, "dispatch", lambda tool, args=None: called.append(tool))
    rehearsal["front"] = 4242                                  # the owner's own window is in front
    record = p0.run()
    assert record["stopped"]["why"] == "test_window_not_in_front" and record["stopped"]["scenario"] == "threads_sms"
    assert not called                                           # nothing was sent anywhere
    assert set(record["not_tested"]) == set(p0.ORDER) and record["failed"] == []
    assert rehearsal["closed"] == ["77"] and rehearsal["stopped"] == 1          # its own window, closed
    assert record["inputs"]["calls"] == 0 and record["installed_xiaoyan"]["unchanged"] is True
    assert (p0.P0_DIR / "record.json").exists() and not (p0.P0_DIR / "record.json.partial").exists()
    # ... and it is never started a second time in the same round.
    with pytest.raises(SystemExit):
        p0.run()
    assert len(rehearsal["opened"]) == 1


def test_a_window_that_did_not_open_is_recorded_and_nothing_is_tried(rehearsal, monkeypatch):
    monkeypatch.setattr(p0, "_open_test_window", lambda p1_, profile, url: {"ok": False, "reason": "window_did_not_open"})
    record = p0.run()
    assert record["stopped"]["why"] == "window_did_not_open" and not rehearsal["closed"]
    assert set(record["not_tested"]) == set(p0.ORDER) and rehearsal["stopped"] == 1


def test_the_restart_needs_the_first_record_and_runs_once(rehearsal, monkeypatch):
    monkeypatch.setattr(common, "verify_pin", lambda: {"commit": "c", "sha256": "s"})
    with pytest.raises(SystemExit):
        p0.restart()                                            # no first record
    p0.P0_DIR.mkdir(parents=True, exist_ok=True)
    (p0.P0_DIR / "record.json").write_text('{"pid": 4321, "stopped": {"why": "test_window_gone"}}', encoding="utf-8")
    with pytest.raises(SystemExit):
        p0.restart()                                            # the first process stopped early: not tested
    assert not (p0.P0_DIR / "record_restart.json").exists() and not rehearsal["opened"]
    (p0.P0_DIR / "record.json").write_text('{"pid": 4321}', encoding="utf-8")
    rehearsal["front"] = 4242
    rec = p0.restart()
    assert rec["first_process_pid"] == 4321 and rec["pid"] != 4321
    assert rec["stopped"]["why"] == "test_window_not_in_front"
    assert {v["status"] for v in rec["verdicts"].values()} == {"not_tested"}
    with pytest.raises(SystemExit):
        p0.restart()                                            # its record is there: once
