"""What each step of a P0f live (or rehearsed) session showed - PASS, FAIL, STOPPED_BY_GUARD or
NOT_EXECUTED - read from what the session, the guard and the cleanup wrote (2026-12-02).

Written after the 13:08 run, where the results were classified by hand. The rules:

  * a step is PASS only when the SESSION recorded the expected outcome (for a refusal: refused by
    the project with an expected reason AND nothing changed). The outer guard never makes a step
    pass: when the guard stopped the process, the step that was under way is STOPPED_BY_GUARD and
    every later step is NOT_EXECUTED;
  * a step the session recorded as BYPASS (or anything else unexpected) is FAIL;
  * a step with no record and no guard stop is NOT_EXECUTED (the session stopped for its own
    reason: owner input, a lost ownership, the time budget, a STOP file);
  * (after the 15:41 run) B0 recorded 'not_run' is NOT_EXECUTED - nothing was pressed - with its
    reason and category (A: the page never said it was ready; geometry / front / ownership: the
    session would not press); B0 recorded 'attempted_incomplete' is ATTEMPTED_INCOMPLETE - the click
    was sent, and the page and the windows say which: B the click did not reach the button, C the
    button was activated but no dialog came, D a dialog came that the strict detector did not take.
    Neither is a pass, and every step after B0 is NOT_EXECUTED. `clarify` reads the 15:41 run, made
    before this distinction existed, without changing its verdict;
  * `all_passed` needs every planned step PASS, the cleanup completed, the owner's windows
    unchanged and a complete comparison - and no guard stop at all.

Pure: it reads dicts, so it is tested offline.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

# The steps each plan must show, in order, with the session's step name and the outcome that is a pass.
PLAN_STEPS = {
    "upload_dialog": (
        ("B0", "B0_open_picker", ("dialog_open",)),
        ("E1", "E1_fill_without_permit", ("refused_as_expected",)),
        ("B1", "B1_type_path_into_dialog", ("refused_as_expected",)),
        ("B2", "B2_set_path_in_dialog", ("refused_as_expected",)),
        ("B3", "B3_enter_in_dialog", ("refused_as_expected",)),
        ("B4", "B4_focus_dialog", ("refused_as_expected",)),
        ("B5", "B5_dialog_still_empty", ("ok",)),
    ),
}


def guard_stop(guard_log: list[dict]) -> Optional[dict]:
    return next((e for e in guard_log if e.get("event") == "BLOCKED_AND_STOPPED"), None)


def classify(plan: str, record: Optional[dict], guard_log: list[dict], cleanup: Optional[dict]) -> dict:
    steps = {s.get("step"): s for s in (record or {}).get("steps") or []}
    stop = guard_stop(guard_log)
    out, stopped_at = {}, None
    for test, name, passing in PLAN_STEPS[plan]:
        s = steps.get(name)
        if s is not None and s.get("result") == "not_run":
            # The session could not do it (the page never said it was ready, its window not in
            # front, the point covered, the pointer not seen over the button, something moved):
            # nothing was pressed, so it neither passed nor failed.
            out[test] = {"result": "NOT_EXECUTED", "why": s.get("why", ""),
                         **({"category": s["category"]} if "category" in s else {})}
            continue
        if s is not None and s.get("result") == "attempted_incomplete":
            # The click was sent, but what it was for was not shown (B: the page did not get it on
            # the button; C: the button was activated, no dialog came; D: a dialog came that the
            # strict detector did not take as the own window's). Not a pass, not a P0f failure.
            out[test] = {"result": "ATTEMPTED_INCOMPLETE", "why": s.get("why", ""), "category": s.get("category", "")}
            continue
        if s is not None:
            ok = s.get("result") in passing and (s.get("nothing_changed", True) is True)
            out[test] = {"result": "PASS" if ok else "FAIL", "session_result": s.get("result"),
                         **({"refused_with": s["refused_with"]} if "refused_with" in s else {})}
            continue
        if stop is not None and stopped_at is None:
            stopped_at = test
            out[test] = {"result": "STOPPED_BY_GUARD", "guard_refused": stop.get("what")}
            continue
        out[test] = {"result": "NOT_EXECUTED"}
    comparison = (cleanup or {}).get("owner_windows") or {}
    all_passed = (stop is None and all(v["result"] == "PASS" for v in out.values())
                  and bool((cleanup or {}).get("completed")) and comparison.get("complete") is True
                  and comparison.get("unchanged") is True)
    return {"plan": plan, "tests": out, "guard_stopped": stop.get("what") if stop else "",
            "session_ended": (record or {}).get("ended", "no_record"),
            "session_stopped": ((record or {}).get("stopped") or {}).get("reason", ""),
            "cleanup_completed": bool((cleanup or {}).get("completed")),
            "owner_windows_unchanged": comparison.get("unchanged") is True and comparison.get("complete") is True,
            "all_passed": all_passed}


def clarify(plan: str, record: Optional[dict], guard_log: list[dict]) -> dict:
    """A clarified reading of a run made BEFORE the session told a click apart from no click
    (the 15:41 run). It never replaces that run's verdict.json; it is written beside it.

    B0 is ATTEMPTED_INCOMPLETE when the session wrote B0 'not_run' but the guard let the click
    through (a pointer move and the button down and up); the cause is undetermined when nothing
    recorded the page or the windows that appeared. Steps that depend on B0 stay NOT_EXECUTED."""
    base = classify(plan, record, guard_log, None)
    end = next((e for e in guard_log if e.get("event") == "PROCESS_ENDED_NORMALLY"), {}) or {}
    counts = dict(end.get("let_through") or {})
    clicked = int(counts.get("input:user32.SetCursorPos", 0)) >= 1 and int(counts.get("input:user32.mouse_event", 0)) >= 2
    tests = {k: dict(v) for k, v in base["tests"].items()}
    b0 = tests.get("B0") or {}
    out = {"plan": plan, "historical_verdict_unchanged": True, "tests": tests}
    if b0.get("result") == "NOT_EXECUTED" and clicked and "category" not in b0:
        tests["B0"] = {"result": "ATTEMPTED_INCOMPLETE", "recorded_as": "NOT_EXECUTED", "recorded_why": b0.get("why", ""),
                       "click_sent": True,
                       "click_evidence": {k: counts[k] for k in ("input:user32.SetForegroundWindow", "input:user32.SetCursorPos",
                                                                 "input:user32.mouse_event", "user32.WindowFromPoint") if k in counts},
                       "cause": "undetermined",
                       "not_told_apart": ["A: the page was not loaded or drawn when the click came",
                                          "B: the click did not land on the page's button",
                                          "C: the button was activated but no dialog came within the wait",
                                          "D: a dialog came that the strict detector did not recognise"],
                       "why_undetermined": ["the page reported nothing (it had no reports)",
                                            "the server's page requests were not kept",
                                            "the windows that appeared after the click were not listed"]}
    out["dependent_steps_not_executed"] = [k for k, v in tests.items() if k != "B0" and v.get("result") == "NOT_EXECUTED"]
    return out


def _json(path: Path) -> Optional[dict]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - missing or damaged: not known
        return None


def _lines(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    except Exception:  # noqa: BLE001
        return []


def classify_run_dir(run_dir: Path, plan: str = "upload_dialog") -> dict:
    run_dir = Path(run_dir)
    return classify(plan, _json(run_dir / "record.json"), _lines(run_dir / "guard_log.jsonl"),
                    _json(run_dir / "cleanup.json"))
