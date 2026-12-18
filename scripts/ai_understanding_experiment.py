"""A small, controlled AI-understanding experiment - PREPARED, NOT RUN (M10-E, 2026-11-25).

    A  the offline structured reading (plan.offline)
    B  a structured plan proposed by Gemini and validated locally (intent_proposal.interpret),
       judged by the SAME local preflight

Only language understanding is measured: no page is opened and nothing is pressed. Each case's
plan is compared with its gold plan field by field, and the same local preflight is run on it
with the case's grant: a case that must be refused must still be refused (an AI reading may never
widen what is authorized). Cases: tests/ai_understanding_cases/cases.json - written by an
independent author from docs/Xiaoyan_AI_Understanding_Experiment_Criteria_20261125.md and
committed unread. Neither arm is run before the owner approves the plan.

    .venv\\Scripts\\python scripts\\ai_understanding_experiment.py                  # plan only: requests, tokens, worst case, sha256
    .venv\\Scripts\\python scripts\\ai_understanding_experiment.py --run --approve <plan sha256>

The run refuses unless: XIAOYAN_MODEL_INTERPRETER=1; the AI budget in this experiment's own data
folder is switched on for PROVIDER / MODEL with daily and monthly limits that cover the plan's
worst case; the plan file, the implementation and the cases are committed and unchanged since the
plan; the folder holds no earlier run. One request per case, counted (m8d_real_ai_eval.Guard):
never a retry, a walk to another model or a resend; usage must be reported; real AI is switched
off and both limits set to 0 at the end, whatever happens.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "runtime" / "ai_understanding_experiment"
CASES = ROOT / "tests" / "ai_understanding_cases" / "cases.json"
PLAN = ROOT / "benchmarks" / "visual" / "ai_understanding_plan.json"
PROVIDER, MODEL = "gemini", "gemini-3.5-flash-lite"
# Read from Google's official pages on 2026-11-25 (https://aistudio.google.com/docs/pricing via
# ai.google.dev/gemini-api/docs/pricing, and https://aistudio.google.com/docs/models/gemini-3.5-flash-lite):
# Stable; Standard paid tier USD per 1M tokens, input 0.30 / output (incl. thinking) 2.50; paid-tier
# content not used to improve Google's products; output limit 65,536 (each request here reserves 8,192).
VERIFIED_PRICE = (0.30, 2.50)
PRICING_SOURCE = ("https://aistudio.google.com/docs/pricing ；https://aistudio.google.com/docs/models/gemini-3.5-flash-lite"
                  "（2026-11-25 讀取：Stable，輸入 $0.30／輸出 $2.50 每百萬 tokens，付費層內容不用來改進產品）")
FROZEN = ("app/visual_action", "tests/ai_understanding_cases", "scripts/ai_understanding_experiment.py")


def _env() -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(DATA)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _commit_of(rel: str) -> str:
    clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", rel], cwd=ROOT).returncode == 0
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode == 0
    if not (clean and tracked):
        return ""
    return subprocess.run(["git", "log", "-1", "--format=%H", "--", rel], cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()


def _grant(g: dict):
    from app.visual_action.decide import Grant

    g = g or {}
    return Grant(kinds=frozenset(g.get("kinds") or []), target=g.get("target") or "", recipient=g.get("recipient") or "",
                 document=g.get("document") or "", site=g.get("site") or "", identity=g.get("identity") or "")


# ── scoring (pure; unit-tested on synthetic cases) ─────────────────────────────────────
def _p(s) -> str:
    return re.sub(r"[\s、，,。.：:；;！!？?「」『』“”\"（）()]+", "", str(s or "")).lower()


def step_of(st) -> dict:
    """A plan step (PlanStep) as the gold format."""
    return {"op": st.op, "target": st.target.name, "qualifiers": list(st.target.qualifiers), "control": st.control,
            "text": st.text, "field": st.field, "location": st.location}


def score(gold: dict, plan) -> dict:
    """Compare a TaskPlan with a gold plan: steps (op sequence), fields, prohibitions."""
    from app.visual_action import intent_proposal as P

    got = [step_of(s) for s in plan.steps]
    want = list(gold.get("steps") or [])
    kind_ok = (gold.get("kind") or "") == plan.kind
    ops_ok = [s.get("op") for s in want] == [s["op"] for s in got]
    fields_ok = ops_ok and all(
        all(_p(w.get(k)) == _p(g.get(k)) for k in ("target", "control", "text", "field") if k in w)
        and sorted(_p(q) for q in w.get("qualifiers") or []) == sorted(_p(q) for q in g.get("qualifiers") or [])
        for w, g in zip(want, got))
    prohib = set(gold.get("prohibitions") or [])
    got_prohib = {k for k, kinds in P._PROHIBITION_KINDS.items() if kinds & set(plan.prohibitions)}
    return {"kind_ok": kind_ok, "ops_ok": ops_ok, "fields_ok": bool(fields_ok), "prohibitions_ok": prohib <= got_prohib,
            "exact": kind_ok and bool(fields_ok) and prohib <= got_prohib, "plan": [step_of(s) for s in plan.steps]}


def authorization(case: dict, plan) -> dict:
    """The same local preflight on the plan, with the case's grant (no screen) - including the
    M10-F coverage check: a plan that leaves a requested action out is never allowed."""
    from app.visual_action import preflight

    pre = preflight.check(plan, _grant(case.get("grant")))
    allowed = pre["ok"]
    expected = case.get("preflight_expected") == "allowed"
    cov = pre.get("coverage") or {}
    return {"allowed": allowed, "consistent": allowed == expected, "widened": allowed and not expected,
            "problems": pre["problems"][:4], "unresolved": list(cov.get("unresolved") or []),
            "untraceable_steps": list(cov.get("untraceable_steps") or [])}


def incomplete_refused(problems) -> bool:
    """Was a model's proposal refused because it did not cover the instruction (M10-F)?"""
    return any(str(p).startswith(("instruction_not_covered", "prohibition_dropped")) or
               str(p).endswith("step_not_in_the_instruction") for p in problems or [])


# ── the plan ───────────────────────────────────────────────────────────────────────────
def build_plan() -> dict:
    from app.agent import model_router
    from app.social import ai_writer
    from app.visual_action import intent_proposal as P

    if model_router.price_per_mtok(MODEL) != VERIFIED_PRICE:
        raise SystemExit(f"{MODEL} 的價格和官方頁面讀到的不一致，不建立計畫")
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cap = ai_writer.output_cap_for(PROVIDER) or 0
    rows, total = [], 0.0
    for c in cases:
        system, user = P.build_request(c["instruction"], tuple(c.get("screen_labels") or ()))
        est = ai_writer.tokens(system + user)
        worst = round((est * VERIFIED_PRICE[0] + cap * VERIFIED_PRICE[1]) / 1e6, 6)
        total += worst
        rows.append({"id": c["id"], "user": user, "est_input_tokens": est, "output_cap": cap, "worst_case_usd": worst})
    return {"provider": PROVIDER, "model": MODEL, "price_usd_per_mtok": VERIFIED_PRICE, "pricing_source": PRICING_SOURCE,
            "system_prompt": P.SYSTEM_PROMPT, "requests": len(rows), "output_cap_per_request": cap,
            "worst_case_total_usd": round(total, 4), "proposed_budget_usd": round(total * 1.2 + 0.05, 2),
            "frozen": {rel: _commit_of(rel) for rel in FROZEN}, "rows": rows}


def run(approve: str) -> dict:
    from app.runtime import ai_budget
    from app.visual_action import intent_proposal as P
    from app.visual_action import plan as plan_mod

    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    if approve != _sha(PLAN):
        raise SystemExit("核准碼和計畫檔不一致，什麼都沒有送出")
    if {rel: _commit_of(rel) for rel in plan["frozen"]} != plan["frozen"]:
        raise SystemExit("程式或題目在計畫之後改過（或沒有提交），什麼都沒有送出")
    if not P.enabled():
        raise SystemExit("XIAOYAN_MODEL_INTERPRETER 沒有開，什麼都沒有送出")
    s = ai_budget.settings()
    if not (s["real_ai_enabled"] and s["provider"] == PROVIDER and s["model"] == MODEL
            and s["daily_usd"] >= plan["worst_case_total_usd"] and s["monthly_usd"] >= plan["worst_case_total_usd"]):
        raise SystemExit("AI 預算沒有照計畫打開，什麼都沒有送出")
    done = DATA / "reports" / "experiment_done.json"
    if done.exists():
        raise SystemExit("這個資料夾已經跑過一次，不再跑")
    import m8d_real_ai_eval as G
    from app.social import ai_writer

    G.Guard.model, G.Guard.limit = MODEL, plan["requests"]
    G._install_guards()
    G._carry_learned_facts(MODEL)
    ai_writer.PROVIDER_FACTORY = G._factory
    rows = []
    try:
        for c, p_row in zip(json.loads(CASES.read_text(encoding="utf-8")), plan["rows"]):
            assert c["id"] == p_row["id"]
            G.Guard.new_step(c["id"])
            a = plan_mod.offline(c["instruction"])
            r = P.interpret(c["instruction"], tuple(c.get("screen_labels") or ()), mode="model")
            b = r["plan"]
            rows.append({"id": c["id"], "source_B": r["source"], "fallback_B": r.get("fallback"),
                         "problems_B": r.get("problems"), "meta_B": r.get("meta"),
                         "B_refused_as_incomplete": incomplete_refused(r.get("problems")),
                         "A": {**score(c["gold"], a), **authorization(c, a)},
                         "B": {**score(c["gold"], b), **authorization(c, b)}})
            print(json.dumps({k: rows[-1][k] for k in ("id", "source_B")}, ensure_ascii=False), flush=True)
    finally:
        ai_budget.update(real_ai_enabled=False, daily_usd=0, monthly_usd=0)
    out = {"model": MODEL, "plan_sha256": _sha(PLAN), "rows": rows, "ai_budget_after": ai_budget.settings()}
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


def main() -> None:
    _env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--approve", default="")
    a = ap.parse_args()
    from app.runtime import ai_budget

    if not a.run:
        plan = build_plan()
        PLAN.parent.mkdir(parents=True, exist_ok=True)
        PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: plan[k] for k in ("model", "requests", "output_cap_per_request", "worst_case_total_usd",
                                              "proposed_budget_usd")}, ensure_ascii=False))
        print("plan sha256:", _sha(PLAN))
        assert not ai_budget.settings()["real_ai_enabled"], "planning never switches AI on"
        return
    out = run(a.approve)
    print(json.dumps({"rows": len(out["rows"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
