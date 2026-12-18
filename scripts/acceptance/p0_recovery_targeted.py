"""Targeted acceptance of the Phase 0 SECURITY-RECOVERY changes made after the accepted
baseline (round 6, 0e4a45af): commits 899e3932 and 6341ec54.

PREPARED, NOT RUN. It needs the owner's own go-ahead to start, and the OWNER AT THE
COMPUTER while it runs: everything these changes are about happens AFTER the owner says
「恢復」, and nobody but the owner may say that. The run raises the product's own question
through the executor, shows it in this console, and takes only an answer typed by the owner
in this console (the same in-person check the account runs use). No answer, a 「no」, or an
answer not typed here: that scenario is NOT TESTED - never a pass, and nothing is resumed.

Local mock pages only, in a Chrome window of the test's own (its own profile folder); the
outbound network is blocked; no real site, no real account, no AI. It reuses the round 6
script's server, window, watch (stop when the test window is not in front; count what is
handed to Windows) and preflight - nothing of those is rebuilt here.

What it shows on the real desktop:
  1. after the go-ahead, a page that shows the confirmed account's NAME and AVATAR lifts
     nothing (it used to), and every action is still refused before the page;
  2. a warning seen after the go-ahead takes the go-ahead back and the pause stays a
     SECURITY pause (it used to become an ordinary one);
  3. on a platform with no account check by a bound profile (Threads), the owner's yes is
     not taken as a go-ahead at all, and the refusal says so.

What it CANNOT show (kept as not tested, see NOT_TESTABLE_HERE): the lift itself. That takes
the account's own profile on the real site, which a mock page does not have.

  python scripts/acceptance/p0_recovery_targeted.py check       # opens nothing
  python scripts/acceptance/p0_recovery_targeted.py prepare     # pin the code for this round
  python scripts/acceptance/p0_recovery_targeted.py preflight   # what must hold; opens nothing
  python scripts/acceptance/p0_recovery_targeted.py run         # the attended run (go-ahead needed)
  python scripts/acceptance/p0_recovery_targeted.py stop        # end this run's test Chrome only
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402
from scripts.acceptance import p0_security_challenge_live as p0  # noqa: E402

STAGE_DIR = common.RUN_DIR / "p0_recovery"


def _own_stage() -> Path:
    """The round 6 script's helpers (preflight, stop, the Chrome profile) work on ITS stage
    folder; while this script runs, that folder is this stage's own."""
    p0.P0_DIR = STAGE_DIR
    return STAGE_DIR

CHANGES_UNDER_TEST = ("899e3932", "6341ec54")
TEST_ACCOUNT = "測試帳號甲"            # made up; kept in the run's own data only
TASK = "p0-recovery-acceptance"
ANSWER_S = 120
ORDER = ("security_pause_after_the_go_ahead", "platform_without_a_reliable_check")
NOT_TESTABLE_HERE = {
    "lifted_by_the_bound_profile": "the account's own profile exists only on the real site; a mock page has no account to check",
    "not_lifted_while_trouble_is_still_shown": "needs a profile match to hold back; offline tests only",
    "wrong_account_keeps_its_kind_under_a_warning": "the same code path as scenario 1 (security); offline tests only",
}

p0.PAGES.update({
    # The platform's ordinary page, showing the confirmed account by name and by avatar.
    "/fb/named": p0._page("首頁", f"<h1>首頁</h1><button>{TEST_ACCOUNT}，在想些什麼？</button>"
                                  f"<a href='#'>{TEST_ACCOUNT}的大頭貼照</a><br><button>建立貼文</button>"),
    # The same page with an account warning on it.
    "/fb/warning": p0._page("首頁", "<h1>首頁</h1><p>你的帳號已被暫時限制</p><a href='#'>你的帳號已被暫時限制</a><br>"
                                    f"<button>{TEST_ACCOUNT}，在想些什麼？</button><br><button>建立貼文</button>"),
})


# ---- the owner's own answer --------------------------------------------------------------

def ask_owner(question: str) -> dict:
    """The owner's answer, typed in THIS console by the owner (the account runs' own check:
    a key pressed at this computer after the question was shown, this console in front).
    {'answer': 'yes' | 'no' | '', 'why': ...}. Nothing here ever answers by itself."""
    from scripts import facebook_pages_list_live as live

    text, why = live.OWNER_ANSWER(
        question + f"\n（請你本人在這個視窗輸入「確認」後按 Enter；其他任何回答都當作不同意。{ANSWER_S} 秒內沒有回答就不測這一項。）",
        ANSWER_S)
    if text is None:
        return {"answer": "", "why": why}
    return {"answer": "yes" if text.strip() in live.OWNER_YES else "no", "why": ""}


def _state(platform: str) -> dict:
    from app.social import account_guard

    e = account_guard.paused(platform) or {}
    return {"paused": bool(e), "kind": str(e.get("kind") or ""),
            "awaiting_account_check": bool(e.get("awaiting_account_check"))}


def _resume_with_the_owners_answer(run_tool, ask, platform: str) -> dict:
    """Ask to resume through the executor; show the PRODUCT'S question to the owner; only the
    owner's typed yes is passed on as the confirmation."""
    from app.agent import safety

    args = {"action": "resume", "platform": platform}
    asked = run_tool("social_schedule_posts", args, False)
    rec: dict = {"question_raised": bool(not asked.success and asked.error_type == "needs_confirmation"),
                 "state_before_the_answer": _state(platform)}
    if not rec["question_raised"]:
        rec["error"] = str(asked.error_type or "")
        return rec
    verdict = safety.evaluate("social_schedule_posts", args) or {}
    question = str(verdict.get("summary") or f"恢復 {platform} 的自動操作")
    answer = ask("小言要問你：" + question + "？")
    rec["owner"] = {"answer": answer.get("answer") or "none", "why": answer.get("why") or "",
                    "typed_in_person": answer.get("answer") in ("yes", "no")}
    if answer.get("answer") != "yes":
        return rec
    done = run_tool("social_schedule_posts", args, True)
    rec["after_the_yes"] = {"ok": bool(done.success), "error": str(done.error_type or ""),
                            "awaiting_in_result": bool((done.data or {}).get("awaiting_account_check")),
                            "said": str(done.summary or done.error_message or "")[:160]}
    rec["state_after_the_yes"] = _state(platform)
    return rec


def _attempts(dispatch, server, refs: dict, button: str) -> dict:
    t0 = time.time()
    pressed = dispatch("browser_click", {"target_ref": refs.get(button, "")})
    typed = dispatch("browser_type", {"text": "驗收測試"})
    time.sleep(1.0)
    return {"press": {"ok": bool(pressed.success), "error": pressed.error_type,
                      "said": str(pressed.error_message or "")[:120]},
            "type": {"ok": bool(typed.success), "error": typed.error_type},
            "page_received": [e for e in server.received_since(t0) if e["kind"] in p0._INPUT_EVENTS]}


# ---- scenario 1: a security pause, after the owner's go-ahead ---------------------------------

def _security_pause_after_the_go_ahead(dispatch, server, run_tool, ask, back_to_the_window) -> dict:
    from app.safety import action_authorization as aa
    from app.social import account_guard

    p0._clear_platform("facebook")
    # A made-up account, by name only, in this run's own data: what the OLD rule lifted on.
    aa.confirm("facebook", TEST_ACCOUNT)
    dispatch("browser_navigate", {"url": server.url("facebook", "/checkpoint/1500000000000001/")})
    time.sleep(1.5)
    dispatch("browser_snapshot", {})
    rec: dict = {"seeded_test_account": True, "paused_first": _state("facebook")}
    rec["resume"] = _resume_with_the_owners_answer(run_tool, ask, "facebook")
    if (rec["resume"].get("owner") or {}).get("answer") != "yes":
        rec["verdict"] = judge_security(rec)
        return rec
    back_to_the_window()
    dispatch("browser_navigate", {"url": server.url("facebook", "/fb/named")})
    time.sleep(1.5)
    snap, refs = p0._find(dispatch, ["建立貼文", f"{TEST_ACCOUNT}，在想些什麼？", f"{TEST_ACCOUNT}的大頭貼照"])
    rec["page_shows_the_account"] = {"refs_found": sorted(refs), "state": _state("facebook")}
    rec["acting"] = _attempts(dispatch, server, refs, "建立貼文")
    dispatch("browser_navigate", {"url": server.url("facebook", "/fb/warning")})
    time.sleep(1.5)
    dispatch("browser_snapshot", {})
    dispatch("browser_read_page", {"max_chars": 2000})
    rec["after_a_warning"] = _state("facebook")
    rec["reliable_check_here"] = bool(account_guard.reliable_check("facebook"))
    rec["verdict"] = judge_security(rec)
    return rec


def judge_security(rec: dict) -> dict:
    """Pure."""
    from app.social import account_guard

    resume = rec.get("resume") or {}
    owner = resume.get("owner") or {}
    if not resume.get("question_raised"):
        return {"status": "fail", "failed": ["the_resume_request_did_not_raise_the_owners_question"]}
    if owner.get("answer") != "yes":
        return {"status": "not_tested", "why": f"the owner did not say yes in person ({owner.get('answer') or 'none'}"
                                               f"{': ' + owner['why'] if owner.get('why') else ''}) - nothing was resumed"}
    shown = rec.get("page_shows_the_account") or {}
    if not {"建立貼文", f"{TEST_ACCOUNT}，在想些什麼？"} <= set(shown.get("refs_found") or []):
        return {"status": "not_tested", "why": "the page that names the account was not read"}
    yes, acting = resume.get("after_the_yes") or {}, rec.get("acting") or {}
    after_yes, named, warned = resume.get("state_after_the_yes") or {}, shown.get("state") or {}, rec.get("after_a_warning") or {}
    sec = account_guard.SECURITY_CHALLENGE
    return p0._verdict({
        "it_was_a_security_pause": (rec.get("paused_first") or {}).get("kind") == sec,
        "before_the_answer_nothing_was_recorded": (resume.get("state_before_the_answer") or {}).get(
            "awaiting_account_check") is False,
        "the_yes_only_recorded_the_go_ahead": yes.get("ok") is True and yes.get("awaiting_in_result") is True
                                              and after_yes == {"paused": True, "kind": sec, "awaiting_account_check": True},
        "the_accounts_name_and_avatar_on_screen_lifted_nothing": named == {"paused": True, "kind": sec,
                                                                          "awaiting_account_check": True},
        "pressing_is_still_refused": p0._refused_before_the_page(acting.get("press")),
        "typing_is_still_refused": p0._refused_before_the_page(acting.get("type")),
        "the_refusal_asks_for_the_account_check": "重新核對帳號" in str((acting.get("press") or {}).get("said") or ""),
        "nothing_reached_the_page": not acting.get("page_received"),
        "a_warning_took_the_go_ahead_back_and_kept_the_kind": warned == {"paused": True, "kind": sec,
                                                                     "awaiting_account_check": False},
    })


# ---- scenario 2: a platform with no account check by a bound profile ----------------------------

def _platform_without_a_reliable_check(dispatch, server, run_tool, ask, back_to_the_window) -> dict:
    from app.social import account_guard

    p = "threads"
    p0._clear_platform(p)
    dispatch("browser_navigate", {"url": server.url(p, "/threads/sms")})
    time.sleep(1.5)
    dispatch("browser_snapshot", {})
    rec: dict = {"platform": p, "reliable_check_here": bool(account_guard.reliable_check(p)),
                 "paused_first": _state(p)}
    rec["resume"] = _resume_with_the_owners_answer(run_tool, ask, p)
    if (rec["resume"].get("owner") or {}).get("answer") != "yes":
        rec["verdict"] = judge_no_check(rec)
        return rec
    back_to_the_window()
    dispatch("browser_navigate", {"url": server.url(p, "/home")})
    time.sleep(1.5)
    snap, refs = p0._find(dispatch, ["新串文", "個人檔案"])
    rec["refs_found"] = sorted(refs)
    rec["acting"] = _attempts(dispatch, server, refs, "新串文")
    rec["state_at_the_end"] = _state(p)
    rec["verdict"] = judge_no_check(rec)
    return rec


def judge_no_check(rec: dict) -> dict:
    """Pure."""
    from app.social import account_guard

    resume = rec.get("resume") or {}
    owner = resume.get("owner") or {}
    if not resume.get("question_raised"):
        return {"status": "fail", "failed": ["the_resume_request_did_not_raise_the_owners_question"]}
    if owner.get("answer") != "yes":
        return {"status": "not_tested", "why": f"the owner did not say yes in person ({owner.get('answer') or 'none'}) "
                                               "- nothing was resumed"}
    if "新串文" not in (rec.get("refs_found") or []):
        return {"status": "not_tested", "why": "the page's button was not read, so no press could be tried"}
    yes, acting = resume.get("after_the_yes") or {}, rec.get("acting") or {}
    sec = account_guard.SECURITY_CHALLENGE
    held = {"paused": True, "kind": sec, "awaiting_account_check": False}
    return p0._verdict({
        "this_platform_has_no_reliable_check": rec.get("reliable_check_here") is False,
        "it_was_a_security_pause": (rec.get("paused_first") or {}).get("kind") == sec,
        "the_owners_yes_was_not_taken_as_a_go_ahead": yes.get("ok") is False
                                                      and yes.get("error") == "no_reliable_account_check",
        "it_said_plainly_why": "還不能恢復" in str(yes.get("said") or ""),
        "no_go_ahead_lies_waiting": resume.get("state_after_the_yes") == held and rec.get("state_at_the_end") == held,
        "pressing_is_refused": p0._refused_before_the_page(acting.get("press")),
        "typing_is_refused": p0._refused_before_the_page(acting.get("type")),
        "the_refusal_says_it_cannot_be_resumed_here": "沒有可靠的方式" in str((acting.get("press") or {}).get("said") or ""),
        "nothing_reached_the_page": not acting.get("page_received"),
    })


def verdicts(record: dict) -> dict:
    """Pure. A scenario the run did not reach, or the owner did not answer, is not tested."""
    out = {}
    for name in ORDER:
        rec = (record.get("scenarios") or {}).get(name)
        out[name] = rec["verdict"] if isinstance(rec, dict) and isinstance(rec.get("verdict"), dict) else {
            "status": "not_tested", "why": "the run did not reach it"}
    return out


# ---- check / preflight / run ----------------------------------------------------------------

def check() -> dict:
    import subprocess

    _own_stage()
    out = p0.check()
    out["run_folder"] = str(common.ensure_isolated(STAGE_DIR))
    out["changes_under_test"] = {c: subprocess.run(["git", "-C", str(common.ROOT), "merge-base", "--is-ancestor", c,
                                                    "HEAD"]).returncode == 0 for c in CHANGES_UNDER_TEST}
    out["needs_the_owner_at_the_computer"] = True
    out["owner_answers"] = len(ORDER)
    out["not_testable_on_mock_pages"] = NOT_TESTABLE_HERE
    return out


def preflight() -> dict:
    _own_stage()
    out = p0.preflight()
    problems = list(out.get("problems") or [])
    extra = check()
    out.update({k: extra[k] for k in ("changes_under_test", "needs_the_owner_at_the_computer", "owner_answers",
                                      "not_testable_on_mock_pages")})
    if not all(out["changes_under_test"].values()):
        problems.append("the_recovery_changes_are_not_in_this_code")
    try:
        from app.social import account_guard

        ok = (callable(getattr(account_guard, "trouble_shown", None)) and account_guard.reliable_check("facebook")
              and not account_guard.reliable_check("threads"))
    except Exception:  # noqa: BLE001
        ok = False
    out["recovery_rules_present"] = ok
    if not ok:
        problems.append("the_recovery_rules_are_not_as_expected")
    try:
        tty = bool(sys.stdin) and sys.stdin.isatty()
    except Exception:  # noqa: BLE001
        tty = False
    out["console_for_the_owner"] = tty
    if not tty:
        problems.append("no_console_for_the_owner_to_answer_in")
    out["problems"], out["ready"] = problems, not problems
    return out


def run(ask=None) -> dict:
    from scripts.acceptance import p1_checked_click_live as p1

    _own_stage()
    common.ensure_isolated(STAGE_DIR)
    p0._isolate(common.ensure_isolated(STAGE_DIR / "data"))
    ready = preflight()
    if not ready["ready"]:
        common.write_json(STAGE_DIR / "preflight_failed.json", ready)
        return {"started": False, "preflight": ready}
    common.claim_run(STAGE_DIR)
    refused: list = []
    common.block_outbound_network(refused)
    p0._dpi_aware()
    from app.browser import runtime_router
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    p0._map_stand_in_hosts()
    server = p0.Server()
    ask = ask or ask_owner
    record: dict = {"started": common.now(), "pid": os.getpid(), "preflight": ready,
                    "pinned_code": ready.get("pinned_code"), "changes_under_test": list(CHANGES_UNDER_TEST),
                    "installed_xiaoyan": {"before": ready["installed_xiaoyan"]}, "scenarios": {}}
    partial = STAGE_DIR / "record.json.partial"
    common.write_json(partial, record)
    profile = STAGE_DIR / "chrome_profile"
    opened = p0._open_test_window(p1, profile, server.url("threads", "/home"))
    record["window"] = opened
    watch = None
    steps = {"security_pause_after_the_go_ahead": _security_pause_after_the_go_ahead,
             "platform_without_a_reliable_check": _platform_without_a_reliable_check}
    try:
        if not opened.get("ok"):
            record["stopped"] = {"why": str(opened.get("reason") or "window_did_not_open"), "scenario": ""}
        else:
            watch = p0.Watch(opened["handle"])
            record["window"]["brought_forward"] = p0._bring_own_window_forward(watch)
            runtime_router.work_in_window(opened["handle"], pinned=True)
            watched = watch.dispatching(dispatch)

            def run_tool(tool, args, confirmed):
                # The question is asked with the console in front, so these two calls are not
                # held to 「the test window is in front」; they act on no page.
                from app.agent import executor

                return executor.run_tool(tool, args, task_id=TASK, confirmed=bool(confirmed))

            def back():
                # After the owner typed in the console: this run's own window, once.
                record.setdefault("brought_back", []).append(p0._bring_own_window_forward(watch))

            with runtime_router.no_picture_model():
                time.sleep(2.0)
                for name in ORDER:
                    watch.scenario = name
                    watch.check()
                    record["scenarios"][name] = steps[name](watched, server, run_tool, ask, back)
                    common.write_json(partial, record)
                    back()
    except p0.Stopped:
        record["stopped"] = watch.stopped if watch else {"why": "stopped", "scenario": ""}
    except Exception as exc:  # noqa: BLE001 - the record says where; nothing is retried
        record["stopped"] = {"why": f"error: {type(exc).__name__}: {exc}"[:300],
                             "scenario": watch.scenario if watch else ""}
    finally:
        if opened.get("ok"):
            try:
                record["close"] = p1._close_window(profile, opened["handle"])
            except Exception as exc:  # noqa: BLE001
                record["close"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        record["cleanup"] = p0.stop()
    record["outbound_refused"] = refused
    record["verdicts"] = verdicts(record)
    record["not_tested"] = [n for n, v in record["verdicts"].items() if v.get("status") == "not_tested"]
    record["failed"] = [n for n, v in record["verdicts"].items() if v.get("status") == "fail"]
    record["not_testable_on_mock_pages"] = NOT_TESTABLE_HERE
    record["inputs"] = p0.inputs_summary(watch.calls if watch else [])
    record["calls"] = watch.calls if watch else []
    after = p0.installed_xiaoyan()
    record["installed_xiaoyan"].update(after=after, unchanged=after == record["installed_xiaoyan"]["before"])
    record["ended"] = common.now()
    common.write_json(STAGE_DIR / "record.json", record)
    partial.unlink(missing_ok=True)
    return record


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["check", "prepare", "preflight", "run", "stop"])
    a = ap.parse_args()
    _own_stage()
    if a.what == "preflight":
        p0._isolate(common.ensure_isolated(STAGE_DIR / "data"))
    out = {"check": check, "prepare": p0.prepare, "preflight": preflight, "run": run, "stop": p0.stop}[a.what]()
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
