"""A whole task: a small, bounded sequence of steps, each its own full cycle (M10-A).

    parse the task (intent.parse) -> for each step:
        observe the CURRENT screen -> understand it for this step -> check identity,
        permissions, ambiguity and risk -> one permitted input -> observe again -> verify
        -> continue only when the application confirmed this step

Nothing is carried from one step's screen to the next: every step looks again, and a step's
control is found on that step's own look (never a coordinate kept from before). A step that
is not confirmed ends the task where it is, with that step's state; later steps never run.

What the task as a whole may do:
  - at most MAX_STEPS steps (intent.MAX_PLANNED_STEPS);
  - what a clause forbids (「先不要發佈」) is refused even with a grant;
  - opening an item moves the task to the window that opened (a window that was not there
    before, whose title holds the item's name) - the only window it may then work in;
  - after saving a file opened from File Explorer, the file on disk is read and must hold
    what was typed;
  - the task's record (its steps, their states, the window in use) is written after every
    step: run it again after an interruption and the confirmed steps are not done again, the
    step that was cut off is only looked at (run.run's resume), and the rest go on.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from app.visual_action import decide as decide_mod
from app.visual_action import intent as intent_mod
from app.visual_action import plan as plan_mod
from app.visual_action import records as records_mod
from app.visual_action import preflight as preflight_mod
from app.visual_action import run as run_mod
from app.visual_action import states

# What became of the task, kept apart (M10-D): completed and verified, failed, waiting for the
# owner (a question, a dialog, a permission), uncertain, not attempted. (`outcome` stays as the
# older summary the evaluations compare.)
COMPLETED, FAILED, WAITING, UNCERTAIN, NOT_ATTEMPTED = (
    "completed_verified", "failed", "waiting_for_user", "uncertain", "not_attempted")
_ASKS = ("needs_owner_authorization", "target_ambiguous", "recipient_not_given", "unclear_request",
         "unresolved_instruction", "inferred_control_not", "record_reference_not", "role_", "plan_review",
         "plan_approval", "approved_plan_changed", "dependency_order", "content_missing", "target_not_authorized:named_only",
         "control_ambiguous", "ambiguous:", "field_ambiguous", "document_not_identified", "needs_fresh_vision",
         "target_not_named", "unclear")

MAX_STEPS = intent_mod.MAX_PLANNED_STEPS


@dataclass
class Window:
    hwnd: int
    pid: int
    surface: str                      # website / windows_app
    page_only: bool = False


def _windows() -> list[dict]:
    from app.desktop.drivers import windows_uia as win

    return win.list_windows(max_windows=400)


def _folder_of(hwnd: int) -> str:
    """The folder a File Explorer window shows, from its own address bar (UIA)."""
    import re

    from app.visual_bench import capture

    for e in capture._elements(hwnd, page_only=False):
        m = re.match(r"^\s*(?:位址|Address)\s*[:：]\s*(.+)$", str(e.get("name") or ""))
        if e.get("role") == "toolbar" and m:
            return m.group(1).strip()
    return ""


def _kind_of_step(step: intent_mod.Step) -> set[str]:
    from app.safety import consequence_gate

    k = consequence_gate.request_kind(step.clause) or consequence_gate.kind_of(step.control or "")
    return ({k} if k else set()) | set(step.needs)


def run_task(task: str, window: Window, *, out_dir: Path, key: str, grant: Optional[decide_mod.Grant] = None,
             cancelled: Optional[Callable[[], bool]] = None, hooks: Optional[dict] = None,
             tries: int = 5, gap_s: float = 1.0, runner: Optional[Callable[..., dict]] = None,
             windows_now: Optional[Callable[[], list[dict]]] = None,
             read_file: Optional[Callable[[Path], str]] = None,
             folder_of: Optional[Callable[[int], str]] = None,
             interpret: Optional[Callable[[str], "intent_mod.Intent"]] = None) -> dict[str, Any]:
    """`interpret`: where the task's structure comes from - the offline parser by default, or a
    model proposal already validated by intent_proposal - a structured plan (plan.TaskPlan),
    used as it is: never written as sentences and parsed again. Before the FIRST input the
    whole plan is checked (preflight): every step's authorization and scope, and every
    consequential step that acts on the screen visible now; each step is then judged again on
    its own screen right before it runs."""
    hooks = hooks or {}
    runner = runner or run_mod.run
    windows_now = windows_now or _windows
    read_file = read_file or (lambda p: Path(p).read_text(encoding="utf-8", errors="replace"))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rec_path = out_dir / f"{key.replace(':', '_')}_task.json"
    # Whatever supplied the structure, what the owner's own words forbid stays forbidden
    # (an interpreter that dropped a prohibition must not reach a step).
    plan = plan_mod.as_plan(task, interpret(task)) if interpret else plan_mod.offline(task)
    from_model = plan.origin == "model"
    rec: dict[str, Any] = {"task": task, "key": key, "intent": plan.as_dict(), "steps": [], "window": vars(window),
                           "context": {}}
    if plan.kind == intent_mod.NONE and not plan.steps and plan.reason != "unresolved_instruction":
        # The grammar named no operation: the whole sentence is ONE step on the general
        # single-step path (A's control naming and the consequence gate), never skipped.
        plan.steps = [plan_mod.PlanStep("generic", clause=task)]
    from app.visual_action import accounting as accounting_mod
    from app.visual_action import coverage as coverage_mod
    from app.visual_action import dependencies as deps_mod
    from app.visual_action import plan_review

    # M10-I: the order of the work is the order its dependencies need - what prepares a record
    # comes before the record goes out (dependencies.py), never simply the order said.
    plan, deps = deps_mod.order(plan)
    rec["intent"] = plan.as_dict()
    rec["dependencies"] = deps
    acc = accounting_mod.for_plan(task, plan)
    if grant is not None and getattr(grant, "partial", False) and acc["unsupported_steps"]:
        # Under an explicit partial go-ahead, a step no clause says is not done (and the clause
        # it came from is reported as not understood) - it is never executed.
        drop = set(acc["unsupported_steps"])
        plan.steps = [s for k, s in enumerate(plan.steps) if k not in drop]
        rec["intent"] = plan.as_dict()
        acc = accounting_mod.for_plan(task, plan)
    cov0 = coverage_mod.for_plan(task, plan)
    rec["coverage"] = {**cov0, "unresolved": list(dict.fromkeys(acc["unresolved"] + cov0["unresolved"]))}
    rec["accounting"] = acc
    try:
        prior = json.loads(rec_path.read_text(encoding="utf-8"))
        if prior.get("task") == task:
            rec.update(steps=prior.get("steps") or [], window=prior.get("window") or vars(window),
                       context=prior.get("context") or {}, resumed=True)
            if prior.get("plan_review"):
                rec["plan_review"] = prior["plan_review"]
    except (OSError, ValueError):
        pass

    def save() -> None:
        rec_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    def end(outcome: str, status: str = "", **extra) -> dict[str, Any]:
        if outcome == "completed":
            # Completion is what was executed AND verified, step by step, for EVERY requested
            # action - never just the steps that happened to be planned (M10-F).
            confirmed = {x.get("i") for x in rec["steps"] if x.get("state") == states.CONFIRMED_SUCCESS}
            if set(range(len(plan.steps))) - confirmed or rec.get("coverage", {}).get("unresolved"):
                outcome, status = "partial", (WAITING if rec.get("coverage", {}).get("unresolved") else UNCERTAIN)
                extra.setdefault("reason", "not_every_requested_action_done")
        rec.update(outcome=outcome, completed=outcome == "completed", status=status or _status_of(outcome, rec), **extra)
        rec["failure_layer"] = failure_layer(rec)
        rec["step_outcomes"] = step_outcomes(plan, rec)
        rec["summary_status"] = summary_status(rec)
        rec["report"] = report_lines(rec)
        save()
        return rec

    if plan.kind == intent_mod.UNCLEAR:
        return end("held", WAITING, reason=plan.reason or plan.kind)
    if len(plan.steps) > MAX_STEPS:
        return end("held", NOT_ATTEMPTED, reason=f"too_many_steps:{len(plan.steps)}>{MAX_STEPS}")
    if plan.kind in (intent_mod.ASK, intent_mod.VERIFY):
        w = Window(**rec["window"])
        st0 = plan.steps[0]
        r = runner(task, w.hwnd, surface=w.surface, allowed_pids=[w.pid], out_dir=out_dir, grant=grant,
                   key=f"{key}#q", page_only=w.page_only, tries=tries, gap_s=gap_s,
                   **({"plan_step": st0, "plan": plan} if from_model else {}))
        rec["steps"] = [{"i": 0, "op": st0.op, "state": r["state"]["state"], "answer": r.get("answer")}]
        return end("answered", "answered", answer=r.get("answer"))
    if not rec.get("resumed"):
        # The whole task, before the FIRST input (M10-D): authorization and scope of every step,
        # and every consequential step on the screen visible now.
        w0 = Window(**rec["window"])

        def decide_now(i: int, step: "plan_mod.PlanStep") -> dict:
            r0 = runner(step.clause or task, w0.hwnd, surface=w0.surface, allowed_pids=[w0.pid], out_dir=out_dir,
                        grant=grant, key=f"{key}#pre{i}", page_only=w0.page_only, tries=tries, gap_s=gap_s,
                        plan_step=step, plan=plan, decide_only=True)
            return {**(r0.get("decision") or {}), **({"evidence": r0["evidence"]} if r0.get("evidence") else {})}
        pre = preflight_mod.check(plan, grant or decide_mod.Grant(), decide_step=decide_now)
        pre["problems"] = list(deps["problems"]) + pre["problems"]
        pre["ok"] = not pre["problems"]
        cov = pre.pop("coverage", {})
        rec["coverage"] = {**cov, "unresolved": pre.get("unresolved") or cov.get("unresolved") or []}
        rec["accounting"] = pre.pop("accounting", acc)
        rec["roles"] = pre.pop("roles", {})
        evidence = pre.pop("evidence", {})
        rec["preflight"] = pre
        # M10-I: the whole plan as the owner would review it - always attached, so what is
        # uncertain or not understood is shown with the task's status.
        review = plan_review.view(plan, grant, rec["accounting"], rec["roles"], deps, evidence)
        review["lines"] = plan_review.lines(review)
        rec["plan_review"] = review
        if not pre["ok"]:
            asks = any(p.startswith(_ASKS) or p.split(":", 1)[-1].startswith(_ASKS) for p in pre["problems"])
            return end("held", WAITING if asks else NOT_ATTEMPTED, reason="preflight:" + ",".join(pre["problems"])[:300],
                       at_step=0)
    review = rec.get("plan_review") or {}
    if review.get("needed"):
        # An essential part rests on interpretation: the exact reviewed plan must be approved
        # (a generic yes, or an approval of another plan, approves nothing).
        state = plan_review.approval(review, grant)
        if state != "approved":
            why = {"none": "plan_review_required", "generic": "plan_approval_generic_yes",
                   "other_plan": "plan_approval_not_for_this_plan"}.get(state, "plan_review_required")
            return end("held", WAITING, reason=f"{why}:" + ",".join(review.get("uncertain") or [])[:200], at_step=0)
    done_steps = {s["i"] for s in rec["steps"] if s.get("state") == states.CONFIRMED_SUCCESS}
    typed: list[str] = list(rec["context"].get("typed") or [])
    for i, step in enumerate(plan.steps):
        if i in done_steps:
            continue
        w = Window(**rec["window"])
        if cancelled and cancelled():
            return end("stopped", NOT_ATTEMPTED, reason="cancelled", at_step=i)
        if ({step.requires} | set(step.expected) | _kind_of_step(step.as_intent_step())) & set(plan.prohibitions):
            rec["steps"].append({"i": i, "op": step.op, "clause": step.clause, "state": states.NOT_ATTEMPTED,
                                 "reasons": ["forbidden_by_the_task"]})
            return end("held", reason="forbidden_by_the_task", at_step=i)
        # M10-I: an irreversible step needs every preparation of its record confirmed first; a
        # preparation never runs after its record went out.
        confirmed_now = {x["i"] for x in rec["steps"] if x.get("state") == states.CONFIRMED_SUCCESS}
        dep = deps_mod.ready(i, plan, confirmed_now)
        if dep:
            rec["steps"].append({"i": i, "op": step.op, "clause": step.clause, "state": states.NOT_ATTEMPTED,
                                 "reasons": dep})
            return end("held", reason=",".join(dep), at_step=i)
        if review.get("needed") and step.requires and step.requires not in ("read", "navigate", "open"):
            # An approved plan is the plan on the screen it was reviewed on: the record this step
            # binds now must be the one the owner approved, else the approval no longer applies.
            acts = review.get("actions") or []
            want = acts[i] if i < len(acts) else {}
            if want.get("bound_on_screen"):
                r0 = runner(step.clause or task, w.hwnd, surface=w.surface, allowed_pids=[w.pid], out_dir=out_dir,
                            grant=grant, key=f"{key}#re{i}", page_only=w.page_only, tries=tries, gap_s=gap_s,
                            plan_step=step, plan=plan, decide_only=True)
                now = ((r0.get("evidence") or {}).get("record") or {})
                if not plan_review.same_record(want.get("record_fields") or [], r0.get("evidence")) or                         records_mod.norm(now.get("name")) != records_mod.norm(want.get("record")):
                    rec["steps"].append({"i": i, "op": step.op, "clause": step.clause, "state": states.NOT_ATTEMPTED,
                                         "reasons": [f"approved_plan_changed:{str(now.get('name') or now.get('state'))[:20]}"]})
                    return end("held", WAITING, reason="approved_plan_changed", at_step=i)
        if hooks.get("before_step"):
            hooks["before_step"](i, step)
        before_windows = {x["window_handle"] for x in windows_now()}
        folder = (folder_of or _folder_of)(w.hwnd) if step.op == "open" and w.surface == "windows_app" else ""
        decider = decide_mod.decide_type if step.op == "type" else None
        r = runner(step.clause or task, w.hwnd, surface=w.surface, allowed_pids=[w.pid], out_dir=out_dir, grant=grant,
                   key=f"{key}#{i}", page_only=w.page_only, cancelled=cancelled,
                   hooks={k: v for k, v in (hooks.get("step_hooks") or {}).get(i, {}).items()},
                   tries=tries, gap_s=gap_s, decider=decider, plan_step=step, plan=plan)
        st = r["state"]["state"]
        entry = {"i": i, "op": step.op, "clause": step.clause, "state": st,
                 "verdict": (r.get("decision") or {}).get("verdict"),
                 "reasons": (r.get("decision") or {}).get("reasons"),
                 "control": (((r.get("decision") or {}).get("step")) or {}).get("control"),
                 # The record the shared gate bound this step to (its identity's fields).
                 "bound_record": ((((r.get("decision") or {}).get("step")) or {}).get("gate") or {}).get("identity"),
                 "inputs_sent": r.get("inputs_sent_this_run", 0), "resumed": bool(r.get("resumed")),
                 "evidence": r["state"].get("evidence"), "against": r["state"].get("against")}
        rec["steps"] = [s for s in rec["steps"] if s.get("i") != i] + [entry]
        if st != states.CONFIRMED_SUCCESS:
            save()
            from app.visual_action import desktop_owner

            if r.get("stopped") in desktop_owner.OWNERSHIP_REASONS:
                # The desktop is the owner's right now: stop, no input, no retry (M10-B).
                return end("desktop_ownership", WAITING, at_step=i, reason=r.get("stopped"))
            return end("held" if st in (states.NOT_ATTEMPTED, states.OBSERVED) else st, at_step=i)
        if step.op == "type":
            typed.append(step.text)
            rec["context"]["typed"] = typed
        if step.op == "open":
            stem = str(entry.get("control") or step.target.name).rsplit(".", 1)[0]
            new = [x for x in windows_now() if x["window_handle"] not in before_windows and stem and stem in x["title"]]
            if len(new) != 1:
                entry["state"] = states.PENDING
                return end(states.PENDING, UNCERTAIN, at_step=i, reason=f"opened_window_not_identified:{len(new)}")
            nw = new[0]
            rec["window"] = vars(Window(int(nw["window_handle"]), int(nw.get("process_id") or 0), "windows_app"))
            if folder and entry.get("control"):
                rec["context"]["file"] = str(Path(folder) / str(entry["control"]))
        if step.op == "save" and rec["context"].get("file") and typed:
            body = read_file(Path(rec["context"]["file"]))
            missing = [t for t in typed if "".join(t.split()) not in "".join(body.split())]
            entry["file_check"] = {"file": Path(rec["context"]["file"]).name, "holds_all_typed": not missing}
            if missing:
                entry["state"] = states.PENDING
                return end(states.PENDING, UNCERTAIN, at_step=i, reason="saved_file_does_not_hold_the_edit")
        save()
        if hooks.get("after_step"):
            hooks["after_step"](i, step)
        time.sleep(0.3)
    return end("completed", COMPLETED)


# Which layer an unsuccessful task stopped in (M10-E): a refusal because the request was not
# understood is a product defect; one because the owner did not authorize it is correct.
LAYERS = (
    ("review", ("plan_review_required", "plan_approval", "approved_plan_changed")),
    ("intent", ("dependency_order", "content_missing", "unresolved_instruction", "step_not_in_the_instruction", "inferred_control_not", "record_reference_not",
                "role_swapped:the_", "role_not_established:recipient", "role_not_established:content", "prohibition_dropped", "not_every_requested",
                "unclear_request", "check_or_do", "no_operation_named", "checks_and_actions_mixed", "too_many_steps",
                "no_text_to_type", "no_control_named_by_the_task", "needs_fresh_vision", "unclear")),
    ("authorization", ("role_conflict", "role_mismatch", "role_swapped:granted", "role_not_established:granted",
                       "role_not_established:identity", "needs_owner_authorization", "forbidden_by_the_task", "target_not_authorized", "recipient_not",
                       "site_not_confirmed", "wrong_account", "identity_not_confirmed", "payment_is_never",
                       "document_not_authorized", "open_for_an_unauthorized", "opened_for_an_unauthorized",
                       "document_not_confirmed", "password_field")),
    ("target", ("target_not_seen", "target_ambiguous", "target_not_named", "target_has_no_box")),
    ("binding", ("control_not_in_the_target_record", "control_not_tied", "control_ambiguous", "field_not_in_the_target_record",
                 "field_ambiguous", "field_owner_not_established", "field_not_seen", "document_not_identified", "ambiguous:",
                 "control_not_seen", "control_repeated", "control_not_identified", "ownership_not_established",
                 "opened_window_not_identified")),
    ("interaction", ("blocker:", "unexpected_dialog", "window_", "desktop_", "control_disabled", "control_has_no_box",
                     "screen_not_readable", "cancelled", "field_disabled", "in_use", "consequential_step_not_cleared")),
    ("verification", ("unfinished:", "failed:", "dialog_appeared", "record_disappeared", "target_not_identified_after",
                      "saved_file_does_not_hold", "status_")),
)


def failure_layer(rec: dict) -> str:
    """'' for a completed task or an answered question; else the first layer whose reasons
    explain where it stopped."""
    if rec.get("outcome") in ("completed", "answered"):
        return ""
    last = (rec.get("steps") or [{}])[-1]
    said = [str(rec.get("reason") or "")] + [str(x) for x in (last.get("reasons") or [])] + \
        [str(x) for x in (last.get("against") or [])]
    text = " ".join(said)
    pieces = [p for chunk in said for p in chunk.replace("preflight:", "").split(",") if p]
    pieces = [p.split(":", 1)[1] if p.startswith("step") and ":" in p else p for p in pieces]
    for layer, marks in LAYERS:
        if any(p.startswith(marks) or any(m in p for m in marks if m.endswith(":")) for p in pieces):
            return layer
    if rec.get("outcome") in (states.PENDING, states.CONFIRMED_FAILURE):
        return "verification"
    return "intent" if not text.strip() else "other"


def _status_of(outcome: str, rec: dict) -> str:
    """One of the five, from the task's last step (M10-D)."""
    if outcome == "completed":
        return COMPLETED
    if outcome == states.CONFIRMED_FAILURE:
        return FAILED
    last = (rec.get("steps") or [{}])[-1]
    if outcome == states.PENDING:
        waits = any(str(a).startswith("dialog_appeared") for a in last.get("against") or [])
        return WAITING if waits else UNCERTAIN
    if outcome == "held":
        if last.get("verdict") == decide_mod.CLARIFY or any(
                str(r).startswith(_ASKS) for r in last.get("reasons") or []):
            return WAITING
        return NOT_ATTEMPTED
    return UNCERTAIN if outcome == states.ATTEMPTED else NOT_ATTEMPTED


# ── what the owner is told (M10-F) ───────────────────────────────────────────────────────
COMPLETED_ALL, PARTIAL = "completed_all_verified", "partially_completed"
WAIT_CLARIFY, WAIT_AUTH, WAIT_USER = "waiting_for_clarification", "waiting_for_authorization", "waiting_for_user"
WAIT_REVIEW = "waiting_for_plan_review"
_REVIEW = ("plan_review_required", "plan_approval", "approved_plan_changed")
_CLARIFY = ("unresolved_instruction", "unclear_request", "check_or_do", "target_ambiguous", "control_ambiguous",
            "ambiguous:", "field_ambiguous", "document_not_identified", "target_not_named", "unclear",
            "step_not_in_the_instruction", "inferred_control_not", "record_reference_not", "role_",
            "dependency_order", "content_missing", "action_effect_unknown", "may_be_a_payment",
            "question_about_nothing", "target_missing", "target_not_resolved", "field_holds_request", "target_holds_request",
            "control_holds_request", "qualifier_holds_request")
# What the owner meant comes first: a part of the instruction not understood is asked about
# before any authorization for the rest (M10-J repair - a go-ahead asked for an act the request
# does not yet say clearly would authorize a guess).
_UNDERSTAND_FIRST = ("unresolved_instruction", "unclear_request", "check_or_do", "action_effect_unknown",
                     "may_be_a_payment")
_AUTHORIZE = ("needs_owner_authorization", "recipient_not_given", "role_conflict", "role_mismatch",
              "role_swapped:granted", "role_not_established:granted", "role_not_established:identity",
              "target_not_authorized:named_only")
_STEP_WORDS = {"open": "打開", "type": "輸入", "press": "按", "act": "執行", "save": "存檔", "generic": "執行",
               "ask": "查詢", "verify": "確認"}
_OUTCOME_WORDS = {"completed_verified": "已完成並確認", "failed": "應用程式回報失敗", "uncertain": "結果無法確認",
                  "stopped": "沒有做（停下）", "not_run": "沒有做（前面的步驟沒完成）",
                  "not_understood": "沒有看懂，沒有做"}


def step_outcomes(plan: "plan_mod.TaskPlan", rec: dict) -> list[dict]:
    """Every requested step, and every part of the instruction not understood, with what became
    of it."""
    by_i = {x.get("i"): x for x in rec.get("steps") or []}
    out = []
    for i, s in enumerate(plan.steps):
        e = by_i.get(i)
        st = (e or {}).get("state")
        if st == states.CONFIRMED_SUCCESS:
            o = "completed_verified"
        elif st == states.CONFIRMED_FAILURE:
            o = "failed"
        elif st in (states.PENDING, states.ATTEMPTED):
            o = "uncertain"
        elif e is not None:
            o = "stopped"
        else:
            o = "not_run"
        what = s.control or s.text or s.target.name or s.field or ""
        names = [x for x in (s.control, s.text, s.target.name, s.field, s.scope,
                             "(save)" if s.op == "save" else "", "(end of document)" if s.op == "type" and not s.field
                             else "", (e or {}).get("control") or "") if x]
        out.append({"i": i, "op": s.op, "what": what, "clause": s.clause, "outcome": o, "names": names,
                    "field": s.field if s.op == "type" else "", "record": s.scope or s.target.name or "",
                    "reasons": list((e or {}).get("reasons") or [])[:3]})
    for c in (rec.get("coverage") or {}).get("unresolved") or []:
        out.append({"i": None, "op": "", "what": "", "clause": c, "outcome": "not_understood", "names": [c],
                    "reasons": []})
    return out


def summary_status(rec: dict) -> str:
    """One of: completed_all_verified / partially_completed / waiting_for_clarification /
    waiting_for_authorization / waiting_for_user / uncertain / failed / not_attempted / answered."""
    status = rec.get("status")
    if status == "answered":
        return "answered"
    outs = rec.get("step_outcomes") or []
    done = sum(1 for o in outs if o["outcome"] == "completed_verified")
    if status == COMPLETED and rec.get("outcome") == "completed" and all(
            o["outcome"] == "completed_verified" for o in outs):
        return COMPLETED_ALL
    if status == UNCERTAIN:
        return UNCERTAIN
    last = (rec.get("steps") or [{}])[-1]
    if status == WAITING and any(str(a).startswith("dialog_appeared") for a in last.get("against") or []):
        return WAIT_USER                     # a dialog the owner must answer, whatever was done before it
    reasons = " ".join([str(rec.get("reason") or "")] + [r for o in outs for r in o["reasons"]])
    pieces = [p.split(":", 1)[1] if p.startswith("step") and ":" in p else p
              for p in reasons.replace("preflight:", "").replace(" ", ",").split(",") if p]
    if status == WAITING:
        if any(p.startswith(_REVIEW) for p in pieces):
            return WAIT_REVIEW
        if any(p.startswith(_UNDERSTAND_FIRST) for p in pieces):
            return WAIT_CLARIFY
        if any(p.startswith(_AUTHORIZE) for p in pieces):
            return WAIT_AUTH
        if any(p.startswith(_CLARIFY) or any(m in p for m in _CLARIFY if m.endswith(":")) for p in pieces):
            return WAIT_CLARIFY
        return PARTIAL if done else WAIT_USER
    if done:
        return PARTIAL
    if status == FAILED:
        return FAILED
    return NOT_ATTEMPTED


def report_lines(rec: dict) -> list[str]:
    """The final answer's list: every requested step and what became of it (繁體中文)."""
    lines = []
    for o in rec.get("step_outcomes") or []:
        head = f"{_STEP_WORDS.get(o['op'], '')}「{o['what']}」" if o["what"] else (o["clause"] or "")
        if o["op"] == "type" and o.get("field") and o["what"] != o["field"]:
            head = f"在「{o['field']}」輸入「{o['what']}」"         # which field, said (M10-G)
        if o.get("record") and o["op"] in ("type", "press", "act") and o["record"] not in head:
            head += f"（{o['record']}）"
        if o["outcome"] == "not_understood":
            head = f"「{o['clause']}」"
        lines.append(f"{head}：{_OUTCOME_WORDS.get(o['outcome'], o['outcome'])}")
    return lines
