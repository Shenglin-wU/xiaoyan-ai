"""One observe -> understand -> decide -> act -> observe -> verify cycle, with its record.

The run ledger (runtime.run_ledger, the same record scheduled jobs use) is written BEFORE
any input: a run cut off after an input was sent is found there next time, and the next
run only LOOKS - it reads what the application shows and never sends the input again.

`observer` and `actor` default to the real ones (observe.observe, act.act); tests pass
stand-ins. Nothing here calls an AI service.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from app.runtime import run_ledger
from app.visual_action import act as act_mod
from app.visual_action import decide as decide_mod
from app.visual_action import states, verify
from app.visual_action.observe import WindowGone, for_record, observe
from app.visual_action.understand import understand

JOB = "visual_action"


def _titles() -> list[str]:
    from app.desktop.drivers import windows_uia as win

    return [str(w.get("title") or "") for w in win.list_windows(max_windows=400)]


def _stem(key: str) -> str:
    """The run's file name: the whole key, made safe for a file name (every step of a task has
    its own records - the resume reads the decision that THIS step wrote)."""
    import re

    return re.sub(r"[^0-9A-Za-z_.-]+", "_", key)[-80:]


def _only_look_again(entry: dict) -> bool:
    """An earlier run of this same operation whose input may have reached the window: the run
    only LOOKS - whether it was cut off, ended uncertain, or ended done. Only a run given back
    before anything was sent (released), or one the application refused outright (failed and
    not sent), may send its input again (M10-D)."""
    st = entry.get("status")
    if st == run_ledger.RELEASED:
        return False
    if st in run_ledger.UNFINISHED:
        return run_ledger.may_have_gone_out(entry)
    if st in (run_ledger.UNCERTAIN, run_ledger.DONE):
        return int(entry.get("outward_attempts") or 0) > 0
    return False


def run_key(task: str, hwnd: int, nonce: str = "") -> str:
    return "visual:" + hashlib.sha256(f"{task}|{hwnd}|{nonce}".encode("utf-8")).hexdigest()[:16]


def run(task: str, hwnd: int, *, surface: str, allowed_pids: Iterable[int], out_dir: Path,
        grant: Optional[decide_mod.Grant] = None, expected_identity: str = "", key: str = "",
        page_only: bool = False, url: str = "", cancelled: Optional[Callable[[], bool]] = None,
        hooks: Optional[dict] = None, observer: Optional[Callable[..., dict]] = None,
        actor: Optional[Callable[..., dict]] = None, windows_now: Optional[Callable[[], list[str]]] = None,
        tries: int = 5, gap_s: float = 1.0, use_fixture: bool = True,
        decider: Optional[Callable[..., dict]] = None, plan_step: Any = None, plan: Any = None,
        decide_only: bool = False) -> dict[str, Any]:
    hooks = hooks or {}
    observer = observer or observe
    actor = actor or act_mod.act
    windows_now = windows_now or _titles
    out_dir = Path(out_dir)
    key = key or run_key(task, hwnd)
    rec: dict[str, Any] = {"task": task, "key": key, "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "stages": []}
    t0 = time.perf_counter()
    allowed = list(allowed_pids)

    def look(tag: str) -> tuple[dict, dict]:
        obs = observer(hwnd, out_dir=out_dir, name=f"{_stem(key)}_{tag}", allowed_pids=allowed,
                       page_only=page_only, url=url)
        u = understand(task, obs, surface=surface, expected_identity=expected_identity or
                       (grant.identity if grant else ""), use_fixture=use_fixture, plan_step=plan_step, plan=plan)
        rec["stages"].append({"stage": f"observe:{tag}", "observation": for_record(obs)})
        return obs, u

    def done(state: dict, **extra) -> dict:
        rec.update(state=state, seconds=round(time.perf_counter() - t0, 2), **extra)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{_stem(key)}_record.json").write_text(
                json.dumps(rec, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        except OSError:
            pass
        return rec

    if decide_only:
        # The preflight's look (M10-D): what this step WOULD do on the screen now - nothing is
        # sent and nothing is written to the ledger.
        try:
            _, u0 = look("preflight")
        except WindowGone:
            return {"decision": {"verdict": decide_mod.STOP, "reasons": ["window_gone"]}}
        out = {"decision": (decider or decide_mod.decide)(task, u0, grant=grant)}
        if plan_step is not None:
            from app.visual_action import action_gate

            out["evidence"] = action_gate.screen_evidence(task, u0, grant or decide_mod.Grant(), plan_step)
        return out
    # An earlier run of this same operation was cut off after its input: only look.
    earlier = run_ledger.get(key)
    if earlier and _only_look_again(earlier):
        try:
            obs, u = look("resume")
        except WindowGone:
            run_ledger.finish(key, run_ledger.UNCERTAIN, "中斷後視窗已關閉，無法確認結果")
            return done(states.record(observed=False, attempted=True, result=states.PENDING,
                                      against=["window_gone_after_interruption"]), resumed=True)
        prior = {}
        try:
            prior = json.loads((out_dir / f"{_stem(key)}_record.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        step = ((prior.get("decision") or {}).get("step")) or {}
        if step:
            v = verify.after_interruption(step, u)
            result, ev, against = v["result"], v["evidence"], v["against"]
        else:
            seen = u["outcome"]
            result = states.result_from(seen["evidence"], seen["against"])
            ev, against = seen["evidence"], seen["against"]
        run_ledger.finish(key, run_ledger.DONE if result == states.CONFIRMED_SUCCESS else run_ledger.UNCERTAIN,
                          "中斷後只看畫面，沒有再操作一次")
        rec["stages"].append({"stage": "resume", "note": "input already sent before the interruption; not sent again"})
        rec["decision"] = prior.get("decision")
        return done(states.record(attempted=True, result=result, evidence=ev, against=against),
                    resumed=True, inputs_sent_this_run=0)

    try:
        before_obs, before_u = look("before")
        for n in range(4):                       # a page not read yet is looked at again
            if before_u.get("readable", True):
                break
            time.sleep(1.0)
            before_obs, before_u = look(f"before_again{n}")
    except WindowGone:
        return done(states.record(observed=False), decision={"verdict": decide_mod.STOP, "reasons": ["window_gone"]})
    decision = (decider or decide_mod.decide)(task, before_u, grant=grant)
    rec["understanding"] = {k: before_u[k] for k in ("question", "kind", "target", "target_seen", "target_hits",
                                                      "blockers", "dialogs", "vision_needed", "vision_reason")}
    rec["understanding"]["link"] = {k: before_u["link"].get(k) for k in ("connected", "controls", "reasons")}
    rec["understanding"]["identity"] = before_u.get("identity")
    rec["understanding"]["vision_fixture"] = ({"id": before_u["b"]["fixture_id"], "check": {
        k: before_u["b"]["check"][k] for k in ("accepted", "problems", "decision", "completion")}}
        if before_u.get("b") else None)
    rec["decision"] = decision
    if decision["verdict"] == decide_mod.ACT:
        try:                                    # the decision is on disk before any input
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{_stem(key)}_record.json").write_text(
                json.dumps(rec, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        except OSError:
            pass
    if decision["verdict"] == decide_mod.ANSWER:
        a = decision["answer"]
        return done(states.record(answered=True, evidence=a["evidence"], against=a["against"]), answer=a,
                    inputs_sent_this_run=0)
    if decision["verdict"] != decide_mod.ACT:
        return done(states.record(), inputs_sent_this_run=0)
    from app.visual_action import action_gate

    if not action_gate.cleared(decision["step"]):
        # A consequential input the shared gate did not clear (a decider that skipped it, a
        # step built elsewhere) is never sent - whatever produced it (C12).
        rec["decision"] = {**decision, "verdict": decide_mod.STOP,
                           "reasons": ["consequential_step_not_cleared_by_the_gate"]}
        return done(states.record(), inputs_sent_this_run=0, stopped="consequential_step_not_cleared_by_the_gate")
    if hooks.get("before_act"):
        hooks["before_act"]()
    windows_before = windows_now()
    run_ledger.begin(key, job=JOB, title=task[:60], kind=JOB)
    with run_ledger.running(key):
        if cancelled and cancelled():
            sent = {"sent": False, "reason": "cancelled_before_input"}
        else:
            label = f"{decision['step'].get('action')}:{decision['step'].get('control') or decision['step'].get('key')}"
            sent = actor(before_obs, decision["step"], cancelled=cancelled,
                         before_input=lambda: run_ledger.mark_outward(label))
    rec["input"] = sent
    if not sent.get("sent"):
        if sent.get("marked"):
            # The input was being sent when it failed: it may have reached the window.
            run_ledger.finish(key, run_ledger.UNCERTAIN, sent.get("reason") or "")
            return done(states.record(attempted=True, result=states.PENDING, against=[str(sent.get("reason"))]),
                        inputs_sent_this_run=1, stopped=sent.get("reason"))
        # Nothing reached the window: given back (the ledger allows a new run), said why.
        run_ledger.release(key, sent.get("reason") or "")
        return done(states.record(), inputs_sent_this_run=0, stopped=sent.get("reason"))
    if hooks.get("after_act"):
        hooks["after_act"]()                       # tests: a crash here leaves the ledger COMMITTING
    try:
        _, after_u, verdict = verify.settle(task, before_u, decision["step"], look=lambda i: look(f"after{i}"),
                                            windows_now=windows_now, windows_before=windows_before,
                                            tries=tries, gap_s=gap_s)
    except WindowGone:
        run_ledger.finish(key, run_ledger.UNCERTAIN, "操作後視窗不見了")
        return done(states.record(attempted=True, result=states.PENDING, against=["window_gone_after_input"]),
                    inputs_sent_this_run=1)
    result = verdict["result"]
    run_ledger.finish(key, run_ledger.DONE if result == states.CONFIRMED_SUCCESS else run_ledger.FAILED,
                      result, not_sent=result == states.CONFIRMED_FAILURE)
    return done(states.record(attempted=True, result=result, evidence=verdict["evidence"], against=verdict["against"]),
                inputs_sent_this_run=1, looks_after=verdict.get("looks"))
