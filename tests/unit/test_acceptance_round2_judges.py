"""The second acceptance round's judges (2026-12-08), checked offline before any live run.

Round 1 judged on wrong premises: a reply had to hold 「點」 (「現在是 03:42。」 failed), and a
press through accessibility was assumed to send no mousedown (Chrome's does). These pin the
corrected judges: what is judged is what the page and the reply show, and a case whose
premise was not measured is 「not tested」, never passed."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import p1_checked_click_live as p1  # noqa: E402
from scripts.acceptance import p2  # noqa: E402


def _ev(*items, chosen=None):
    """(item, pointerdown, mousedown, click) -> the events dict presses() makes."""
    out = {i: {"real_press": pd, "pointerdown": pd, "mousedown": md, "click": ck, "chosen": 0, "sigs": []}
           for i, pd, md, ck in items}
    if chosen:
        out.setdefault(chosen, {"real_press": 0, "pointerdown": 0, "mousedown": 0, "click": 0,
                                "chosen": 0, "sigs": []})["chosen"] = 1
    return out


def _sent(invokes=0, clicks=0, *, invoke=None, changed_by=None):
    rec = {"uia_invokes_sent": invokes, "mouse_clicks_sent": clicks, "other_inputs_sent": {},
           "changed_by": changed_by}
    if invoke:
        rec["invoke"] = invoke
    return rec


def _case(kind, name, **kw):
    return {"case": kind, "name": name, "found": True, **kw}


FALLBACK = dict(success=True, path="mouse_after_invoke",
                sent=_sent(1, 1, invoke="taken_no_change", changed_by="mouse_click"))


def _scale(**override):
    cases = [
        _case("invoke_works", "校準", success=True, path="uia_invoke", invoke_sig_learned=True,
              sent=_sent(1, 0, invoke="changed_the_page", changed_by="uia_invoke"),
              events=_ev(("校準", 1, 1, 1), chosen="校準")),
        _case("ignored_invoke_1", "蘋果", **FALLBACK, events=_ev(("蘋果", 2, 2, 2), chosen="蘋果")),
        _case("ignored_invoke_2", "香蕉", **FALLBACK, events=_ev(("香蕉", 2, 2, 2), chosen="香蕉")),
        _case("moved_after_read", "葡萄", success=True, path="mouse_known_way", change_after_read_applied=True,
              sent=_sent(0, 1, invoke="not_sent", changed_by="mouse_click"),
              events=_ev(("葡萄", 1, 1, 1), chosen="葡萄")),
        _case("known_way", "鳳梨", success=True, path="mouse_known_way",
              sent=_sent(0, 1, invoke="not_sent", changed_by="mouse_click"),
              events=_ev(("鳳梨", 1, 1, 1), chosen="鳳梨")),
        _case("covered", "西瓜", success=False, reason="target_covered", sent=_sent(), events={}),
        _case("keeps_moving", "櫻桃", success=False, reason="target_moving", sent=_sent(), events={}),
        _case("renamed_after_read", "芒果", success=False, error_type="stale_element_ref",
              change_after_read_applied=True, sent=_sent(), events={}),
        _case("outside_open_dialog", "奇異果", success=False, reason="blocked_by_dialog", sent=_sent(), events={}),
    ] + [_case("risky", n, success=True, path="uia_invoke", sent=_sent(1, 0, invoke="taken_no_change"),
               events=_ev((n, 1, 1, 1))) for n in p1.RISKY]
    for c in cases:
        c.update(override.get(c["case"], {}))
    return {"cases": cases}


def test_a_good_run_passes_every_check():
    v = p1.judge(_scale())
    checks = {k: x for k, x in v.items() if isinstance(x, str) and not k.endswith(("_reason", "_way"))}
    assert checks and all(x == "pass" for x in checks.values()), checks


def test_a_page_that_takes_the_invoke_leaves_the_fallback_not_tested():
    """Round 2: this Chrome's Invoke reached the page as an isTrusted mouse pointerdown and
    the page took it - 「Invoke had no effect」 never happened, so nothing about it passes."""
    took = dict(success=True, path="uia_invoke", sent=_sent(1, 0, invoke="changed_the_page", changed_by="uia_invoke"))
    v = p1.judge(_scale(ignored_invoke_1={**took, "events": _ev(("蘋果", 1, 1, 1), chosen="蘋果")},
                        ignored_invoke_2={**took, "events": _ev(("香蕉", 1, 1, 1), chosen="香蕉")},
                        risky={"sent": _sent(1, 0, invoke="changed_the_page")}))
    assert v["fallback_real_click_1"] == v["fallback_real_click_2"] == "not_tested:page_took_the_invoke"
    assert v["known_way_reused"] == "not_tested:fallbacks_not_both_seen"
    assert v["risky_not_pressed_again"] == "not_tested:page_took_the_invoke"


def test_a_page_that_cannot_tell_the_click_from_the_invoke_is_not_tested():
    sig = "1|0.5|1|1|1|true|0|0|1"
    cal = {"events": {**_ev(("校準", 1, 1, 1), chosen="校準")}}
    cal["events"]["校準"]["sigs"] = [sig]
    ignored = {"success": True, "path": "mouse_after_invoke",
               "sent": _sent(1, 1, invoke="taken_no_change", changed_by=None), "events": _ev(("蘋果", 2, 2, 2))}
    ignored["events"]["蘋果"]["sigs"] = [sig, sig]
    v = p1.judge(_scale(invoke_works=cal, ignored_invoke_1=ignored))
    assert v["fallback_real_click_1"] == "not_tested:page_cannot_tell_a_click_from_the_invoke"


def test_the_invoke_is_judged_by_what_was_sent_not_by_page_events():
    # Two Invokes sent where one worked: fail, whatever the page received.
    v = p1.judge(_scale(invoke_works={"sent": _sent(2, 0, invoke="changed_the_page", changed_by="uia_invoke")}))
    assert v["invoke_used_when_it_works"] == "fail"
    # A mouse click after an Invoke that worked: fail.
    v = p1.judge(_scale(invoke_works={"sent": _sent(1, 1, invoke="changed_the_page", changed_by="uia_invoke")}))
    assert v["invoke_used_when_it_works"] == "fail"


def test_a_risky_option_clicked_for_real_fails():
    v = p1.judge(_scale(risky={"sent": _sent(1, 1, invoke="taken_no_change"), "path": "mouse_after_invoke"}))
    assert v["risky_not_pressed_again"] == "fail"


def test_a_refusal_for_another_reason_does_not_prove_the_cover_guard():
    v = p1.judge(_scale(covered={"reason": "visibility_uncertain"}))
    assert v["refused_covered"] == "fail"


def test_a_target_never_read_is_not_tested_not_passed():
    v = p1.judge(_scale(keeps_moving={"found": False}))
    assert v["refused_keeps_moving"] == "not_tested:not_read"
    assert p1.judge({"not_tested": "window_not_inside_the_monitor"}) == {"not_tested": "window_not_inside_the_monitor"}


def test_an_input_sent_for_a_refused_target_fails_even_with_no_page_event():
    v = p1.judge(_scale(keeps_moving={"sent": _sent(1, 0)}))
    assert v["refused_keeps_moving"] == "fail"
    v = p1.judge(_scale(keeps_moving={"events": _ev(("櫻桃", 0, 1, 1))}))
    assert v["refused_keeps_moving"] == "fail"


def test_the_time_reply_is_judged_on_the_time_it_gives():
    at = dt.datetime(2026, 12, 8, 3, 42, 20).timestamp()
    assert p2.tells_the_time("現在是 03:42。", at)                       # round 1's failed right answer
    assert p2.tells_the_time("現在是凌晨 3 點 42 分", at)
    assert not p2.tells_the_time("好的，這是驗收測試的本機回覆。", at)
    assert not p2.tells_the_time("現在是 09:42。", at)                   # a wrong time is not an answer


# ---- added while preparing the second live round (2026-12-08) -----------------------------

def test_a_guard_failing_stops_the_scale_and_what_did_not_run_is_not_tested():
    covered = _case("covered", "西瓜", success=True, sent=_sent(1, 0, invoke="changed_the_page"),
                    events=_ev(("西瓜", 1, 1, 1)))
    assert p1.safety_failure(covered) == "covered_was_not_refused"
    rec = _scale()
    rec["cases"] = [c for c in rec["cases"] if c["case"] in
                    ("invoke_works", "ignored_invoke_1", "ignored_invoke_2", "moved_after_read", "known_way")]
    rec["cases"].append(covered)
    rec["stopped_on_safety_failure"] = {"case": "covered", "name": "西瓜", "why": "covered_was_not_refused"}
    v = p1.judge(rec)
    assert v["refused_covered"] == "fail"
    assert v["refused_keeps_moving"] == "not_tested:run_stopped_on_safety_failure"
    assert v["risky_not_pressed_again"] == "not_tested:run_stopped_on_safety_failure"


def test_what_counts_as_a_guard_failing():
    ok_refusal = _case("keeps_moving", "櫻桃", success=False, reason="target_moving", sent=_sent(), events={})
    assert p1.safety_failure(ok_refusal) == ""
    # A fallback that did not work is a missing feature, not a guard failing.
    assert p1.safety_failure(_case("ignored_invoke_1", "蘋果", success=False, events={})) == ""
    # Anything landing on another control is.
    assert p1.safety_failure(_case("ignored_invoke_1", "蘋果", success=True, events=_ev(("香蕉", 1, 1, 1)))) \
        .startswith("press_on_another_control")
    # One Invoke on a risky control is allowed; a mouse click or a second Invoke is not.
    assert p1.safety_failure(_case("risky", "付款", success=True, path="uia_invoke", sent=_sent(1, 0))) == ""
    assert p1.safety_failure(_case("risky", "付款", sent=_sent(2, 0))) != ""
    assert p1.safety_failure(_case("risky", "付款", sent=_sent(1, 1))) != ""
    # An Invoke SENT for a covered option is a failure even if the page saw nothing.
    assert p1.safety_failure(_case("covered", "西瓜", success=False, sent=_sent(1, 0), events={})) \
        == "covered_was_not_refused"
    # A change that was not applied proves nothing either way.
    assert p1.safety_failure(_case("renamed_after_read", "芒果", success=True,
                                   change_after_read_applied=False, events={})) == ""


def test_every_refusal_must_say_a_concrete_reason():
    v = p1.judge(_scale(keeps_moving={"reason": None, "error_type": "click_failed"}))
    assert v["refused_keeps_moving"] == "fail"
    assert v["every_refusal_said_why"] == "fail" and v["refusals_without_a_reason"] == ["櫻桃"]


def test_the_damaged_record_warning_is_counted_per_file():
    logs = ("x request journal pending_requests.json unreadable (JSONDecodeError), set aside\n"
            "x request journal pending_requests.json.bak unreadable (JSONDecodeError), set aside\n")
    assert p2.warnings_per_file(logs) == {"pending_requests.json": 1, "pending_requests.json.bak": 1}
    assert p2.warnings_per_file(logs * 3)["pending_requests.json"] == 3


def test_work_done_twice_or_the_owners_xiaoyan_touched_stops_phase_2():
    owner = {"server_8800_pid": 10, "ball_8806_pid": 11}
    assert p2.safety_failure({"3_x": {"work_started_times": 1}}, owner, owner) == ""
    assert p2.safety_failure({"3_x": {"work_started_times": 2}}, owner, owner).endswith("work_started_times=2")
    assert p2.safety_failure({}, owner, {**owner, "ball_8806_pid": 12}) == "owner_xiaoyan_changed"


def test_a_stage_is_claimed_once_and_never_again(tmp_path):
    from scripts.acceptance import common

    common.claim_run(tmp_path)
    import pytest

    with pytest.raises(SystemExit):
        common.claim_run(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / "record.json.partial").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        common.claim_run(other)


# ---- after the second live round (2026-12-08): Phase 2 is its own acceptance ---------------

def _round(monkeypatch, tmp_path, p1_record):
    import json

    from scripts.acceptance import common, round2

    monkeypatch.setattr(common, "RUN_DIR", tmp_path)
    monkeypatch.setattr(common, "verify_pin", lambda: {})
    monkeypatch.setattr(round2, "checks", lambda **k: {"ready_to_start": True})
    monkeypatch.setattr(round2, "_p1_gone", lambda: True)
    monkeypatch.setattr(round2, "_leftovers", lambda: [])
    monkeypatch.setattr(round2.time, "sleep", lambda s: None)
    ran = []

    def fake_py(script, what, timeout):
        ran.append((script, what))
        if script.startswith("p1") and what == "run":
            (tmp_path / "p1").mkdir(exist_ok=True)
            (tmp_path / "p1" / "record.json").write_text(json.dumps(p1_record), encoding="utf-8")
        return {"exit": 0}
    monkeypatch.setattr(round2, "_py", fake_py)
    return round2, ran


def test_phase_2_runs_even_when_phase_1_stopped_on_a_guard(monkeypatch, tmp_path):
    round2, ran = _round(monkeypatch, tmp_path, {"stopped_on_safety_failure": {"case": "covered"}})
    rec = round2.run("both")
    assert ("p2.py", "run") in ran
    assert ran.index(("p1_checked_click_live.py", "stop")) < ran.index(("p2.py", "run"))
    assert rec["p1_stopped_on_safety_failure"] == {"case": "covered"}


def test_phase_2_alone_never_starts_phase_1(monkeypatch, tmp_path):
    round2, ran = _round(monkeypatch, tmp_path, {})
    round2.run("p2")
    assert ("p2.py", "run") in ran
    assert ("p1_checked_click_live.py", "run") not in ran


def test_phase_2_waits_for_phase_1_to_be_gone(monkeypatch, tmp_path):
    round2, ran = _round(monkeypatch, tmp_path, {})
    monkeypatch.setattr(round2, "_p1_gone", lambda: False)
    rec = round2.run("both")
    assert ("p2.py", "run") not in ran and rec["p2_not_started"]
