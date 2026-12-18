"""The account question is answered by the owner, at this computer - nobody else (2026-12-07).

The owner said he was away from the computer and 「你自己確認」; Claude Code then wrote 「YES」
into the run's console input buffer with a helper of its own, and the account was bound with
nobody at the computer. The owner did not mean that as consent. What the runner now holds:

* an answer counts only when a key was pressed at this computer after the question was shown
  AND the console was the window in front (`typed_here`); an answer written into the console
  by another program has neither, and is refused - nothing is bound;
* a one-time approval starts a run only within 20 minutes of being given (`approval_stale`);
  an older one never starts a new run;
* in the fill part, social_accounts may also read back which accounts are confirmed
  (`confirmed`, local store only); it is not an account check, and confirm / forget stay out.

The runner is loaded from scripts/; Windows' idle clock and window handles are stood in.
"""

from __future__ import annotations

import ctypes
import datetime
import importlib.util
import sys
import time
from pathlib import Path

import pytest

from app.agent import loop, turn_context
from app.tools import registry, results

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("facebook_pages_list_live_answers",
                                                  ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _front(monkeypatch, console=11, front=11):
    monkeypatch.setattr(ctypes.windll.kernel32, "GetConsoleWindow", lambda: console)
    monkeypatch.setattr(ctypes.windll.user32, "GetForegroundWindow", lambda: front)


# 1. an answer no key press at this computer produced is not the owner's
def test_an_answer_written_by_a_program_is_refused(harness, monkeypatch):
    shown = time.monotonic() - 3.0                       # the question was shown 3 s ago
    _front(monkeypatch)
    monkeypatch.setattr(harness.base, "_read_idle_seconds", lambda: 140.0)    # no key for 140 s
    assert harness.typed_here(shown) == "no_key_pressed_at_this_computer"
    monkeypatch.setattr(harness.base, "_read_idle_seconds", lambda: 0.4)      # a key, just now
    assert harness.typed_here(shown) == ""
    _front(monkeypatch, console=11, front=99)            # typed somewhere else
    assert harness.typed_here(shown) == "console_not_in_front"
    monkeypatch.setattr(harness.base, "_read_idle_seconds", lambda: None)
    assert harness.typed_here(shown) == "idle_unreadable"


class _Console:
    def __init__(self, line):
        self.line = line

    def isatty(self):
        return True

    def readline(self):
        time.sleep(0.1)                                  # the owner types for a moment
        return self.line


@pytest.mark.parametrize("idle, front, kept", [(140.0, 11, False), (0.0, 99, False), (0.0, 11, True)])
def test_the_console_takes_only_the_owners_own_typing(harness, monkeypatch, capsys, idle, front, kept):
    monkeypatch.setattr(sys, "stdin", _Console("YES\n"))
    monkeypatch.setattr(harness.base, "_read_idle_seconds", lambda: idle)
    _front(monkeypatch, console=11, front=front)
    answer, why = harness.ask_in_console("q", 2)
    if kept:
        assert (answer, why) == ("YES", "")
    else:
        assert answer is None and why.startswith("answer_not_typed_by_the_owner:")
        assert "不算數" in capsys.readouterr().out


# 2. a one-time approval starts a run soon after it was given, never later
def test_an_old_approval_starts_nothing(harness):
    now = time.time()
    at = lambda s: datetime.datetime.fromtimestamp(now - s).isoformat(timespec="seconds")   # noqa: E731
    assert harness.approval_stale({"approved_at": at(60)}, now) == ""
    assert harness.approval_stale({"approved_at": at(43 * 60)}, now) == "older_than_20_minutes"   # 10:30 -> 11:13
    assert harness.approval_stale({}, now) == "without_approved_at"
    assert harness.approval_stale({"approved_at": "soon"}, now) == "approved_at_unreadable"
    assert harness.approval_stale({"approved_at": at(-3600)}, now) == "approved_in_the_future"


def test_run_refuses_an_old_approval_before_anything(harness, tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(harness.base, "_use_run_data", lambda d: pytest.fail("nothing may start"))
    old = datetime.datetime.fromtimestamp(time.time() - 43 * 60).isoformat(timespec="seconds")
    f = tmp_path / "approval_fill.json"
    harness.sup.write_approval(f, {"scope": "xiaoyan_fb_one_confirm_then_fill_only_live", "state": "unused",
                                   "approved_at": old, "page_name": "測試小店", "categories": ["軟體"],
                                   "facebook_account_name": "王小明"})
    assert harness.run(tmp_path, "page_creation_fill_only") == 2
    assert json.loads(f.read_text(encoding="utf-8"))["state"] == "unused"


# 3. reading back which accounts are confirmed, in the fill part only; never confirm / forget
def test_the_fill_part_may_read_the_confirmed_accounts_and_nothing_more(harness):
    assert harness.account_actions("bind") == {"list", "confirm"}
    for part in ("fill", "recheck", None):
        assert harness.account_actions(part) == {"list", "confirmed"}
    log, part, ran = [], {"now": "fill"}, []
    spec = registry._REGISTRY["social_accounts"]
    real = spec.handler
    try:
        spec.handler = lambda p: (ran.append(p.get("action")), results.ok("ok", {"accounts": []}))[1]
        harness.fence_account_tool(registry, results, log, actions=lambda: harness.account_actions(part["now"]))
        h = spec.handler
        assert h({"action": "confirmed"}).success and h({"action": "list"}).success
        assert not h({"action": "confirm"}).success and not h({"action": "forget"}).success
    finally:
        spec.handler = real
    assert ran == ["confirmed", "list"]
    assert [e["action"] for e in log] == ["confirm", "forget"]


def test_reading_the_confirmed_accounts_is_not_an_account_check(monkeypatch):
    """In a Page-making turn a `confirmed` read neither passes nor ends the turn; the form still
    waits for a check that says ok. A refused call still ends it (never taken as a pass)."""
    turn_context.set_owner_text("自己打開我已經登入的 Facebook，確認帳號以後幫我建立粉絲專頁「測試小店」")
    try:
        ctx: dict = {}
        listed = results.ok("你確認過的帳號：…", {"accounts": [{"platform": "facebook", "name": "王小明"}]},
                            executed=True, verified=True)
        loop._note_account_check(ctx, "social_accounts", listed)
        assert "account_unconfirmed" not in ctx and "account_stop" not in ctx
        assert turn_context.account_check("facebook") != "ok"
        refused = results.fail("outside_this_test", "這一段只核對帳號，不做別的帳號操作。")
        loop._note_account_check(ctx, "social_accounts", refused)
        assert ctx.get("account_unconfirmed") == "facebook"
    finally:
        turn_context.set_owner_text("")


# 4. the approval is claimed in one atomic step, and a used or expired one is never taken again
def _approval(tmp_path, **extra):
    import json

    from tests.unit.test_page_creation_fill_only import _sup

    f = tmp_path / "approval_fill.json"
    f.unlink(missing_ok=True)
    _sup().write_approval(f, {"scope": "xiaoyan_fb_one_confirm_then_fill_only_live", "state": "unused",
                              "approved_at": datetime.datetime.now().isoformat(timespec="seconds"), **extra})
    return f


def _state(f):
    import json

    return json.loads(f.read_text(encoding="utf-8"))["state"]


def test_two_runs_cannot_both_claim_one_approval(harness, tmp_path):
    f = _approval(tmp_path)
    assert harness.claim_approval(f) == ""
    assert harness.claim_approval(f) == "already_claimed"         # the second run, at the same moment


def test_a_used_approval_edited_back_to_unused_is_still_refused(harness, tmp_path):
    import json

    f = _approval(tmp_path)
    assert harness.claim_approval(f) == ""
    data = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps(dict(data, state="unused")), encoding="utf-8")   # someone writes it back
    assert harness.claim_approval(f) == "already_claimed"
    assert harness.run(tmp_path, "page_creation_fill_only") == 2


def test_a_run_that_could_not_start_gives_back_only_a_fresh_approval(harness, tmp_path):
    import json

    f = _approval(tmp_path)
    assert harness.claim_approval(f) == ""
    harness.give_back_approval(f, json.loads(f.read_text(encoding="utf-8")))
    assert _state(f) == "unused" and harness.claim_approval(f) == ""        # nothing ran: given back
    old = datetime.datetime.fromtimestamp(time.time() - 43 * 60).isoformat(timespec="seconds")
    harness.give_back_approval(f, dict(json.loads(f.read_text(encoding="utf-8")), approved_at=old))
    assert _state(f) == "expired" and harness.claim_approval(f) == "already_claimed"


def test_an_approval_that_expires_while_it_is_claimed_is_marked_expired(harness, tmp_path):
    old = datetime.datetime.fromtimestamp(time.time() - 43 * 60).isoformat(timespec="seconds")
    f = _approval(tmp_path, approved_at=old)
    assert harness.claim_approval(f) == "older_than_20_minutes"
    assert _state(f) == "expired" and harness.claim_approval(f) == "already_claimed"


def test_the_run_of_2026_12_07_is_not_evidence_of_the_owners_consent():
    import json

    rd = ROOT / "runtime" / "live_fill_after_confirm_20261207_b"
    if not (rd / "record_fill.json").is_file():
        pytest.skip("the run folder is not on this computer")
    r = json.loads((rd / "record_fill.json").read_text(encoding="utf-8"))
    assert r["bind"]["answered_by"] == "claude_code_not_the_owner"
    assert r["verdict"]["owner_confirmed_in_person"] is False
    assert r["verdict"]["valid_as_authorization_evidence"] is False
    assert (rd / "NOTE_answer_not_by_owner.json").is_file() and (rd / "approval_fill.json.claim").is_file()
