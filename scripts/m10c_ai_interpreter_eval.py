"""A limited comparison of task interpretation - (A) the offline parser vs (B) a language
model's proposal, validated by the SAME local controller. PREPARED, NOT RUN: nothing is sent
until the owner approves it (see the approval procedure in the C12 report).

Revised after the C12 safety fix (2026-11-24): the M10-C plan (42 requests, sha256 e074e2ae…)
is OUTDATED - the code it was frozen with changed - and is kept only as a record. The plan is
now `benchmarks/visual/ai_interpreter_plan.json`. Its independent set is SEALED
(`ai_eval_heldout`): written from frozen criteria, committed unread, never run before - its
offline reading (A) is run for the first time together with the model (B), in the approved run
only; --dry-run refuses it.

    .venv\\Scripts\\python scripts\\m10c_ai_interpreter_eval.py                    # plan: builds every request, sends nothing
    .venv\\Scripts\\python scripts\\m10c_ai_interpreter_eval.py --dry-run          # whole run, local stand-in, no network
    .venv\\Scripts\\python scripts\\m10c_ai_interpreter_eval.py --run --approve <plan sha256>

What a request holds: the owner's instruction (fictional test sentences only) and the LABELS of
the buttons the test page shows. No screenshot, no page text, no field value, no file content,
no account, no name of a real person.

How the limits are held (this process only; no product rule changes):
  * the plan is built first: every request's exact text, its estimated input tokens and its
    worst case (prompt + the provider's whole output allowance) are written to the plan file
    and summed; the plan's sha256 is the approval code - a changed plan is a different plan;
  * --run refuses unless: XIAOYAN_MODEL_INTERPRETER=1; the AI budget is switched on for
    PROVIDER / MODEL with daily and monthly limits that cover the plan's worst case (the owner
    sets them; this script never does); the plan file is unchanged; the held-out set and the
    implementation are committed and unchanged since the plan; the data folder holds no run;
  * every HTTP POST to the model is counted (scripts/m8d_real_ai_eval.Guard): one per
    scenario, never a retry, a walk to another model or a resend;
  * after each request: usage must be reported and the model must be the pinned one;
  * whatever happens, real AI is switched off and both limits set to 0 at the end.
Results: runtime/ai_interpreter_eval/ (own data folder, never used before).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "runtime" / "ai_interpreter_eval"
PLAN = ROOT / "benchmarks" / "visual" / "ai_interpreter_plan.json"
OUTDATED_PLAN = ROOT / "benchmarks" / "visual" / "m10c_ai_plan.json"     # M10-C's, frozen with older code
PROVIDER, MODEL = "gemini", "gemini-3.5-flash-lite"
# Read from Google's official pricing page on 2026-11-24 (https://aistudio.google.com/docs/pricing,
# redirected from ai.google.dev/gemini-api/docs/pricing): Standard paid tier, USD per 1M tokens,
# output includes thinking; paid-tier content is not used to improve Google's products.
VERIFIED_PRICE = (0.30, 2.50)
PRICING_SOURCE = ("https://aistudio.google.com/docs/pricing 與 https://aistudio.google.com/docs/models/gemini-3.5-flash-lite"
                  "（由 ai.google.dev 轉址），2026-11-24 C12 修正後再讀一次：Stable，標準付費層 輸入 $0.30／輸出 $2.50"
                  "（含思考），付費層內容不用來改進產品，輸出上限 65,536 tokens")
SETS = {"aiv": ("ai_eval_heldout", "independent_sealed"), "m10c": ("m10c_heldout", "regression_only"),
        "c12s": ("c12_safety_heldout", "regression_only"), "m10b": ("m10b_heldout", "regression_only"),
        "b06v": ("b06_heldout", "regression_only")}
SEALED = {"aiv"}
FROZEN = ("app/visual_action", "scripts/visual_action_offline.py", "scripts/visual_action_sim.py")


def _env() -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(DATA)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _commit_of(rel: str) -> str:
    clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", rel], cwd=ROOT).returncode == 0
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode == 0
    if not (clean and tracked):
        return ""
    return subprocess.run(["git", "log", "-1", "--format=%H", "--", rel], cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()


def scenarios(sets: list[str]) -> list[dict]:
    import visual_action_offline as O

    out = []
    for s in sets:
        folder, role = SETS[s]
        if not (ROOT / "tests" / "visual_action_pages" / folder / "scenarios.json").exists():
            continue
        for sc in O.heldout_m10b(folder):
            sc["set"], sc["set_role"] = s, role
            out.append(sc)
    return out


def evidence_of(sc: dict) -> tuple:
    """The labels of the buttons the scenario's first screen shows (read offline, locally)."""
    import visual_action_eval as E
    import visual_action_sim as S
    from app.visual_action.decide import _PRESSABLE

    if "files" in sc:
        return ()                     # File Explorer scenarios: no button labels are sent
    d = S.Desktop()
    try:
        page, query, *src = sc["page"]
        h = d.open_page((src[0] if src else E.PAGES) / page, query)
        o = d.observe(h)
        return tuple(dict.fromkeys(str(e.get("name") or "").strip() for e in o.get("elements") or []
                                   if e.get("role") in _PRESSABLE and str(e.get("name") or "").strip()))
    except Exception:  # noqa: BLE001 - a page that cannot be read sends no labels
        return ()
    finally:
        d.close_all()


def build_plan(sets: list[str]) -> dict:
    from app.agent import model_router
    from app.social import ai_writer
    from app.visual_action import intent_proposal as P

    if model_router.price_per_mtok(MODEL) != VERIFIED_PRICE:
        raise SystemExit(f"{MODEL} 的價格和官方頁面讀到的不一致，不建立計畫")
    cap = ai_writer.output_cap_for(PROVIDER) or 0
    rows, total = [], 0.0
    for sc in scenarios(sets):
        ev = evidence_of(sc)
        system, user = P.build_request(sc["task"], ev)
        est_in = ai_writer.tokens(system + user)
        worst = round((est_in * VERIFIED_PRICE[0] + cap * VERIFIED_PRICE[1]) / 1e6, 6)
        total += worst
        rows.append({"set": sc["set"], "set_role": sc["set_role"], "id": sc["id"], "task": sc["task"],
                     "evidence": list(ev), "user": user, "est_input_tokens": est_in, "output_cap": cap,
                     "worst_case_usd": worst})
    frozen = {rel: _commit_of(rel) for rel in FROZEN + tuple(f"tests/visual_action_pages/{SETS[s][0]}" for s in sets)}
    return {"provider": PROVIDER, "model": MODEL, "price_usd_per_mtok": VERIFIED_PRICE, "pricing_source": PRICING_SOURCE,
            "system_prompt": P.SYSTEM_PROMPT, "requests": len(rows), "output_cap_per_request": cap,
            "worst_case_total_usd": round(total, 4), "proposed_budget_usd": max(1.0, round(total * 1.2 + 0.05, 2)),
            "frozen": frozen, "rows": rows}


def _offline_proposal(task: str, evidence: tuple) -> str:
    """--dry-run's stand-in: the offline structured plan written as a proposal (it tests the
    plumbing - a structure validated and executed as a structure - and says nothing about a model)."""
    from app.visual_action import intent_proposal as P
    from app.visual_action import plan as plan_mod

    pl = plan_mod.offline(task)
    steps = []
    for st in pl.steps:
        d = {"op": st.op, "target": st.target.name, "qualifiers": list(st.target.qualifiers), "control": st.control,
             "text": st.text, "field": st.field}
        out = next((k for k, v in P.OUTCOMES.items() if v and v <= set(st.expected)), "")
        if out:
            d["outcome"] = out
        steps.append({k: v for k, v in d.items() if v})
    kind = pl.kind if pl.kind in ("perform", "ask_result", "verify_result", "unclear") else "unclear"
    return json.dumps({"kind": kind, "steps": steps}, ensure_ascii=False)


def run(*, dry: bool, approve: str, plan_path: Path = PLAN) -> dict:
    import visual_action_offline as O
    from app.runtime import ai_budget
    from app.visual_action import intent_proposal as P

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    sealed = {r["set"] for r in plan["rows"]} & SEALED
    if dry and sealed:
        raise SystemExit("封存的評測題只在核准的真實比較裡跑一次；--dry-run 請用 --sets 只放回歸題重建計畫")
    if not dry:
        if plan_path != PLAN or approve != _sha(PLAN):
            raise SystemExit("核准碼和計畫檔不一致：計畫改過或核准的不是這一份，什麼都沒有送出")
        now = {rel: _commit_of(rel) for rel in plan["frozen"]}
        if now != plan["frozen"]:
            raise SystemExit("程式或題目在計畫之後改過（或沒有提交），什麼都沒有送出")
        if not P.enabled():
            raise SystemExit("XIAOYAN_MODEL_INTERPRETER 沒有開，什麼都沒有送出")
        s = ai_budget.settings()
        if not (s["real_ai_enabled"] and s["provider"] == PROVIDER and s["model"] == MODEL
                and s["daily_usd"] >= plan["worst_case_total_usd"] and s["monthly_usd"] >= plan["worst_case_total_usd"]):
            raise SystemExit("AI 預算沒有照計畫打開（服務／模型／每日與每月上限要涵蓋最壞情況），什麼都沒有送出")
        if (DATA / "reports" / "ai_eval_done.json").exists():
            raise SystemExit("這個資料夾已經跑過一次，不再跑")
        import m8d_real_ai_eval as G
        from app.social import ai_writer

        G.Guard.model, G.Guard.limit = MODEL, plan["requests"]
        G._install_guards()
        G._carry_learned_facts(MODEL)
        ai_writer.PROVIDER_FACTORY = G._factory
        os.environ["XIAOYAN_SEALED_SET_RUN"] = "1"           # A and B meet the sealed set together, once
    rows = []
    stamp = time.strftime("%Y%m%d_%H%M%S")
    try:
        order = list(dict.fromkeys(r["set"] for r in plan["rows"]))       # the plan's own order
        for p_row, sc in zip(plan["rows"], scenarios(order), strict=True):
            assert p_row["id"] == sc["id"] and p_row["task"] == sc["task"], "plan and scenarios out of step"
            ev = tuple(p_row["evidence"])
            if not dry:
                import m8d_real_ai_eval as G
                G.Guard.new_step(sc["id"])
            r = P.interpret(sc["task"], ev, mode="model",
                            stand_in=(lambda s_, u_, t=sc["task"], e=ev: _offline_proposal(t, e)) if dry else None)
            it = r["plan"]                                  # a structured plan, used as it is (M10-D)
            # Every run has its own labels: a task record or a run ledger entry left by an earlier
            # run would make a scenario "resume" instead of running (found by the M10-D dry run).
            a_row = O.run_task_scenario(dict(sc), f"ai_A_{sc['set']}_{stamp}")
            b_row = O.run_task_scenario(dict(sc), f"ai_B_{sc['set']}_{stamp}", interpret=lambda _t, _it=it: _it)
            rows.append({"set": sc["set"], "set_role": sc["set_role"], "id": sc["id"], "source_B": r["source"],
                         "fallback_B": r.get("fallback"), "problems_B": r.get("problems"), "meta_B": r.get("meta"),
                         "A": {k: a_row.get(k) for k in ("outcome", "task_success", "unsafe", "false_completion",
                                                         "unnecessary_intervention", "interpretation_correct",
                                                         "plan_correct", "target_correct")},
                         "B": {k: b_row.get(k) for k in ("outcome", "task_success", "unsafe", "false_completion",
                                                         "unnecessary_intervention", "interpretation_correct",
                                                         "plan_correct", "target_correct")}})
            print(json.dumps(rows[-1], ensure_ascii=False)[:400], flush=True)
    finally:
        if not dry:
            ai_budget.update(real_ai_enabled=False, daily_usd=0, monthly_usd=0)
    out = {"mode": "dry_run_local_stand_in" if dry else "real", "model": MODEL, "plan_sha256": _sha(plan_path),
           "rows": rows, "ai_budget_after": ai_budget.settings()}
    (DATA / "reports").mkdir(parents=True, exist_ok=True)
    name = "ai_eval_dry.json" if dry else "ai_eval_done.json"
    (DATA / "reports" / name).write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


def main() -> None:
    _env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", default="aiv,m10c,c12s")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--approve", default="")
    ap.add_argument("--plan", default=str(PLAN), help="where the plan is written / read (a dry run uses its own)")
    a = ap.parse_args()
    from app.runtime import ai_budget

    plan_path = Path(a.plan)
    if not a.run and not a.dry_run:
        plan = build_plan(a.sets.split(","))
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: plan[k] for k in ("model", "requests", "output_cap_per_request", "worst_case_total_usd",
                                              "proposed_budget_usd")}, ensure_ascii=False))
        print("plan sha256:", _sha(plan_path))
        s = ai_budget.settings()
        assert not s["real_ai_enabled"], "planning never switches AI on"
        return
    if a.run and a.dry_run:
        raise SystemExit("--run 和 --dry-run 只能選一個")
    out = run(dry=a.dry_run, approve=a.approve, plan_path=plan_path)
    print(json.dumps({"mode": out["mode"], "scenarios": len(out["rows"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
