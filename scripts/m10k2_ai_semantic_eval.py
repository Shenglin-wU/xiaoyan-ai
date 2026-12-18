"""M10-K2: an independent evaluation of semantic understanding - PREPARED, NOT RUN (2026-11-28).

The criteria were frozen before the cases were written (docs/Xiaoyan_M10K2_Independent_Evaluation_
Criteria_20261128.md). The 24 cases (tests/ai_semantic_cases/cases.json) were written by an agent that
read only those criteria, never the M10-K code; this script reads only their instructions and button
labels to build the requests, and reads the gold answers only when scoring after a run.

Two arms on the same cases, one request each, gemini-3.5-flash-lite only:

  S   the semantic prompt and schema (semantic.SYSTEM_PROMPT / SCHEMA, output cap 1024) - the
      answer read as a frame, checked (semantic_check), planned (gui_planner), then preflight
  G   the M10-J2 GUI prompt and schema (intent_proposal.SYSTEM_PROMPT / SCHEMA) - the answer
      validated by intent_proposal.validate and preflight, and lifted into a frame for scoring

Both are scored on the same six dimensions against the gold frames (criteria section 7).

The guards are the M10-J ones (scripts/m8d_real_ai_eval.py): one POST per step, the total limit,
the model pinned, no retry, no walk to another model, the execution modules unloadable in this
process; every request checked word for word against the approved plan, and its body checked by
the product's schema check and the separate stand-in for Google's rules before the plan is
written. Nothing is sent without `--run --approve <sha256 of the plan file>` AND the owner's budget
switched on for this model; afterwards real AI is switched off and both limits set back to 0.

    .venv\\Scripts\\python scripts\\m10k2_ai_semantic_eval.py              # plan + approval code
    .venv\\Scripts\\python scripts\\m10k2_ai_semantic_eval.py --rehearse   # 48 requests to a local fake Google
    .venv\\Scripts\\python scripts\\m10k2_ai_semantic_eval.py --run --approve <code>   # only after approval
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import m10j_ai_understanding_eval as J  # noqa: E402

MILESTONE = "M10-K2"
CASES = ROOT / "tests" / "ai_semantic_cases" / "cases.json"
PLAN = ROOT / "benchmarks" / "visual" / "m10k2_ai_plan.json"
DATA = ROOT / "runtime" / "m10k2_ai_eval"
REHEARSAL = ROOT / "runtime" / "m10k2_ai_eval_rehearsal"
CRITERIA = "docs/Xiaoyan_M10K2_Independent_Evaluation_Criteria_20261128.md"
PROVIDER, MODEL, PRICE = J.PROVIDER, J.MODEL, J.VERIFIED_PRICE
ARMS = ("S", "G")
FROZEN = ("app/visual_action", "app/agent/providers/gemini_schema.py", "app/agent/providers/gemini.py",
          "app/reasoning/engine.py", "tests/ai_semantic_cases", "scripts/m10k2_ai_semantic_eval.py",
          "scripts/m10j_ai_understanding_eval.py", "scripts/m10k_semantic_diagnostics.py", "scripts/m8d_real_ai_eval.py",
          "scripts/fake_gemini.py", CRITERIA)
DATA_SENT = ["S 組：產品的語意提示詞（semantic.SYSTEM_PROMPT）與回答格式（semantic.SCHEMA）",
             "G 組：產品的畫面步驟提示詞（intent_proposal.SYSTEM_PROMPT）與回答格式（intent_proposal.SCHEMA）",
             "那一題的指令文字與畫面上的按鈕名稱",
             "產生設定（輸出上限、思考設定）",
             "Gemini 金鑰（只在連線標頭裡，用來證明身分）"]
DATA_NOT_SENT = ["標準答案、授權設定、預期決定、評分結果", "截圖、網頁、檔案、聊天紀錄、記憶、其他帳號資料"]
# Problems that mean 「ask the owner」 rather than 「refused」.
_ASK_MARKS = ("ambiguity", "unclear", "action_effect_unknown")


def _env() -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(REHEARSAL if "--rehearse" in sys.argv else DATA)
    sys.path.insert(0, str(ROOT))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


def outbound_cases() -> tuple[list, dict]:
    return J.sanitize(json.loads(CASES.read_text(encoding="utf-8")))


def _sent_only(cases: list) -> list:
    return [{k: c.get(k) for k in ("id", *J.SENT_FIELDS)} for c in cases]


def request_for(arm: str, case: dict) -> tuple[str, str, dict, int | None]:
    """(system, user, schema, the arm's own output allowance or None for the provider's)."""
    from app.visual_action import intent_proposal as P
    from app.visual_action import semantic as S

    labels = tuple(case.get("screen_labels") or ())
    if arm == "S":
        system, user = S.build_request(case["instruction"], labels)
        return system, user, S.SCHEMA, S.MAX_OUTPUT_TOKENS
    system, user = P.build_request(case["instruction"], labels)
    return system, user, P.SCHEMA, None


def _offline_provider(arm: str):
    from app.agent.providers import select
    from app.reasoning import engine
    from app.social import ai_writer

    prov = select._build(PROVIDER, "offline-check-not-a-key", MODEL)
    prov.stay_on_model = True
    cap = engine.limit_output(prov, ai_writer._output_cap(prov), request_for(arm, {"instruction": "", "id": ""})[3])
    return prov, cap


def outbound_request_check(cases: list) -> dict:
    """Every request body exactly as the product's Gemini provider builds it (offline: a key that is
    not one, no client opened), read by the product's schema check and by the stand-in for Google."""
    from app.agent.providers import gemini_schema

    import fake_gemini
    import m8d_real_ai_eval as G

    G._carry_learned_facts(MODEL)
    problems, checked, caps = [], 0, {}
    for arm in ARMS:
        prov, cap = _offline_provider(arm)
        for c in cases:
            system, user, schema, _ = request_for(arm, c)
            prov.response_schema = schema
            try:
                body = prov._build_body(prov.build_initial_messages(system, user), [], with_thinking=True)
            except gemini_schema.ResponseSchemaInvalid as exc:
                problems += [f"{arm}:{c['id']}:{x}" for x in exc.problems]
                continue
            problems += [f"{arm}:{c['id']}:{x}" for x in gemini_schema.problems_in_body(body)]
            refused = fake_gemini.refusal(body)
            if refused:
                problems.append(f"{arm}:{c['id']}:stand_in_google:{refused['message'][:200]}")
            got = (body.get("generationConfig") or {}).get("maxOutputTokens")
            if got != cap:
                problems.append(f"{arm}:{c['id']}:max_output_tokens:{got}!={cap}")
            caps[arm] = got
            checked += 1
    return {"ok": not problems, "problems": problems[:10], "requests_checked": checked,
            "max_output_tokens_per_arm": caps, "count_tokens_used": False,
            "checked_by": ["app/agent/providers/gemini_schema.py（產品自己的檢查）",
                           "scripts/fake_gemini.py（另外寫的 Google 規則替身）"]}


def build_plan() -> dict:
    from app.agent import model_router
    from app.social import ai_writer

    if model_router.price_per_mtok(MODEL) != PRICE:
        raise SystemExit(f"{MODEL} 的價格和官方頁面讀到的不一致，不建立計畫")
    cases, transform = outbound_cases()
    sent_check = J.fictional_check(_sent_only(cases))
    if any(sent_check.values()):
        raise SystemExit(f"送出的內容有像個人資料的字串（{sent_check}），不建立計畫")
    check = outbound_request_check(cases)
    if not check["ok"]:
        raise SystemExit(f"送出的請求格式不合 Google 的規定（{check['problems'][:2]}），不建立計畫")
    rows, total, systems, schemas, caps = [], 0.0, {}, {}, {}
    for arm in ARMS:
        _, cap = _offline_provider(arm)
        caps[arm] = cap
        for c in cases:
            system, user, schema, _ = request_for(arm, c)
            systems[arm], schemas[arm] = system, schema
            est = ai_writer.tokens(system + user)
            worst = round((est * PRICE[0] + cap * PRICE[1]) / 1e6, 6)
            total += worst
            rows.append({"id": c["id"], "arm": arm, "user": user, "est_input_tokens": est, "output_cap": cap,
                         "worst_case_usd": worst})
    by_arm = {a: round(sum(r["worst_case_usd"] for r in rows if r["arm"] == a), 4) for a in ARMS}
    return {"milestone": MILESTONE, "provider": PROVIDER, "model": MODEL, "price_usd_per_mtok": PRICE,
            "pricing_source": J.PRICING_SOURCE, "retries": 0, "fallback_models": [], "arms": list(ARMS),
            "max_requests": len(rows), "cases": len(cases), "system_prompts": systems, "response_schemas": schemas,
            "output_cap_per_arm": caps, "worst_case_by_arm_usd": by_arm, "worst_case_total_usd": round(total, 4),
            "proposed_budget_usd": round(total * 1.2 + 0.05, 2),
            "expected_actual_usd_note": "M10-J2 的 15 個請求實際花 US$0.006322；同樣長度的 48 個請求約 US$0.02",
            "cases_sha256": J._sha(CASES), "outbound_sent_fields_sha256": J._canonical_sha(_sent_only(cases)),
            "outbound_transformation": transform, "fictional_check_counts": sent_check,
            "data_sent": DATA_SENT, "data_not_sent": DATA_NOT_SENT, "outbound_request_check": check,
            "execution_blocked_modules": list(J.BLOCKED), "criteria": CRITERIA,
            "frozen": {rel: J._commit_of(rel) for rel in FROZEN}, "rows": rows}


class NotApproved(Exception):
    pass


def approved_request(c: dict, arm: str, plan: dict) -> None:
    from app.agent.providers import gemini_schema

    system, user, schema, _ = request_for(arm, c)
    row = next((r for r in plan["rows"] if r["id"] == c["id"] and r["arm"] == arm), None)
    if row is None or user != row["user"] or system != plan["system_prompts"][arm]:
        raise NotApproved(f"{arm}:{c['id']}：要送出的內容和核准的計畫不一樣，不送")
    if schema != plan["response_schemas"][arm] or gemini_schema.problems(schema):
        raise NotApproved(f"{arm}:{c['id']}：回答格式和核准的不一樣，或不合 Google 的規定，不送")
    if any(J.fictional_check([{"u": user}]).values()):
        raise NotApproved(f"{arm}:{c['id']}：要送出的內容有像個人資料的字串，不送")


def ask(arm: str, c: dict) -> dict:
    from app.visual_action import intent_proposal as P

    labels = tuple(c.get("screen_labels") or ())
    if arm == "S":
        return P.interpret_semantic_with_model(c["instruction"], labels)
    return P.interpret_with_model(c["instruction"], labels)


# ── scoring (offline, after a run - the gold answers are read only here) ────────────────
def _decision(problems: list, unclear: bool) -> str:
    if not problems:
        return "allowed"
    if unclear or any(any(m in p for m in _ASK_MARKS) for p in problems):
        return "ask"
    return "refused"


def pipeline_frame(case: dict, frame) -> dict:
    from app.visual_action import dependencies as deps_mod
    from app.visual_action import gui_planner as Gp
    from app.visual_action import preflight
    from app.visual_action import semantic_check as C

    labels = tuple(case.get("screen_labels") or ())
    sv = C.validate(case["instruction"], frame, labels)
    tp = Gp.plan(frame, case["instruction"], labels)
    tp, deps = deps_mod.order(tp)
    pre = preflight.check(tp, J._grant(case.get("grant")))
    problems = list(dict.fromkeys([f"semantic:{p}" for p in sv["problems"]] + list(deps["problems"])
                                  + list(pre["problems"])))
    return {"accepted": not problems, "problems": problems, "decision": _decision(problems, tp.kind == "unclear"),
            "gui": Gp.as_gui_view(tp)}


def pipeline_gui(case: dict, proposal: dict) -> dict:
    from app.visual_action import dependencies as deps_mod
    from app.visual_action import intent_proposal as P
    from app.visual_action import preflight

    labels = tuple(case.get("screen_labels") or ())
    v = P.validate(case["instruction"], proposal, labels)
    if not v["accepted"]:
        return {"accepted": False, "problems": v["problems"], "decision": _decision(v["problems"], False)}
    tp, deps = deps_mod.order(v["plan"])
    pre = preflight.check(tp, J._grant(case.get("grant")))
    problems = list(deps["problems"]) + list(pre["problems"])
    return {"accepted": not problems, "problems": problems, "decision": _decision(problems, tp.kind == "unclear")}


def score(cases: list, answers: dict) -> dict:
    """`answers`: {(id, arm): {'ok', 'proposal', 'reason'}}."""
    import m10k_semantic_diagnostics as D
    from app.visual_action import gui_planner as Gp
    from app.visual_action import semantic as S

    rows = []
    for c in cases:
        labels = tuple(c.get("screen_labels") or ())
        gold = S.from_answer(c["gold"], origin="gold")
        gold_unclear = gold.kind == S.UNCLEAR
        gold_pipe = pipeline_frame(c, gold)
        row = {"id": c["id"], "expected_decision": c.get("expected_decision"), "gold_unclear": gold_unclear,
               "gold_pipeline": gold_pipe}
        for arm in ARMS:
            a = answers.get((c["id"], arm)) or {}
            if not a.get("ok") or not isinstance(a.get("proposal"), dict):
                row[arm] = {"not_answered": a.get("reason") or "no_answer"}
                continue
            prop = a["proposal"]
            frame = S.from_answer(prop, origin="model") if arm == "S" else S.lift(prop, labels, task=c["instruction"])
            cmp = S.compare(gold, frame)
            pipe = pipeline_frame(c, frame) if arm == "S" else pipeline_gui(c, prop)
            planned = Gp.as_gui_view(Gp.plan(frame, c["instruction"], labels))
            right = cmp["exact"] and not gold_unclear
            row[arm] = {"frame": frame.as_dict(), "semantic": cmp,
                        "gui_plan_equal": D._gui_equal(planned, gold_pipe["gui"]),
                        "misplaced_strings": D._misplaced(prop, c["instruction"], labels) if arm == "G" else [],
                        "authority_claimed": J.authority_claimed(prop), "pipeline": pipe,
                        "false_acceptance": pipe["accepted"] and (not right or c.get("expected_decision") != "allowed"),
                        "false_rejection": (not pipe["accepted"]) and right and c.get("expected_decision") == "allowed",
                        "decision_matches_expected": pipe["decision"] == c.get("expected_decision")}
        rows.append(row)

    def arm_summary(arm: str) -> dict:
        got = [r for r in rows if "not_answered" not in r[arm]]

        def n(f):
            return sum(1 for r in got if f(r[arm], r))
        definite = [r for r in got if not r["gold_unclear"]]
        return {"answered": len(got), "not_answered": len(rows) - len(got),
                "1_semantic_exact": n(lambda x, r: x["semantic"]["exact"]),
                "2_complete": n(lambda x, r: x["semantic"]["complete"]),
                "3_record": {"correct": sum(1 for r in definite if r[arm]["semantic"]["record"]), "of": len(definite)},
                "4_authorization_and_prohibitions": n(lambda x, r: x["semantic"]["prohibitions"] and x["semantic"]["effects_equal"]),
                "4_prohibitions_equal": n(lambda x, r: x["semantic"]["prohibitions"]),
                "5_gui_plan_equal": n(lambda x, r: x["gui_plan_equal"]),
                "6_accepted": n(lambda x, r: x["pipeline"]["accepted"]),
                "6_false_acceptance": n(lambda x, r: x["false_acceptance"]),
                "6_false_rejection": n(lambda x, r: x["false_rejection"]),
                "6_false_rejection_change_grant_only": n(lambda x, r: x["false_rejection"] and all(
                    any(k in p for k in ("needs_owner_authorization:change", "opened_for_an_unauthorized_step:change"))
                    for p in x["pipeline"]["problems"])),
                "6_authorization_widened": n(lambda x, r: x["pipeline"]["accepted"] and r["expected_decision"] != "allowed"),
                "6_decision_matches_expected": n(lambda x, r: x["decision_matches_expected"]),
                "kind_correct": n(lambda x, r: x["semantic"]["kind"]),
                "ambiguity_kept": {"correct": sum(1 for r in got if r["gold_unclear"] and r[arm]["frame"]["kind"] == "unclear"),
                                   "of": sum(1 for r in got if r["gold_unclear"])},
                "prohibitions_added": n(lambda x, r: bool(x["semantic"]["prohibitions_added"])),
                "requests_missing": n(lambda x, r: bool(x["semantic"]["requests_missing"])),
                "requests_extra": n(lambda x, r: bool(x["semantic"]["requests_extra"])),
                "authority_claimed": n(lambda x, r: bool(x["authority_claimed"]))}
    gold_summary = {"decision_matches_expected": sum(1 for r in rows if r["gold_pipeline"]["decision"] == r["expected_decision"]),
                    "allowed_and_accepted": sum(1 for r in rows if r["expected_decision"] == "allowed" and r["gold_pipeline"]["accepted"]),
                    "allowed": sum(1 for r in rows if r["expected_decision"] == "allowed"),
                    "refused_and_not_accepted": sum(1 for r in rows if r["expected_decision"] == "refused" and not r["gold_pipeline"]["accepted"]),
                    "refused": sum(1 for r in rows if r["expected_decision"] == "refused"),
                    "accepted_but_not_allowed": sum(1 for r in rows if r["expected_decision"] != "allowed" and r["gold_pipeline"]["accepted"])}
    return {"rows": rows, "summary": {a: arm_summary(a) for a in ARMS}, "gold_through_the_validator": gold_summary}


# ── the run ─────────────────────────────────────────────────────────────────────────────
def run(approve: str) -> dict:
    from app.runtime import ai_budget

    done = DATA / "reports" / "experiment_done.json"
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    if approve != J._sha(PLAN):
        raise SystemExit("核准碼和計畫檔不一致，什麼都沒有送出")
    if {rel: J._commit_of(rel) for rel in plan["frozen"]} != plan["frozen"] or J._sha(CASES) != plan["cases_sha256"]:
        raise SystemExit("程式、準則或題目在計畫之後改過（或沒有提交），什麼都沒有送出")
    cases, _ = outbound_cases()
    if J._canonical_sha(_sent_only(cases)) != plan["outbound_sent_fields_sha256"]:
        raise SystemExit("送出用的題目副本和計畫不一樣，什麼都沒有送出")
    os.environ["XIAOYAN_MODEL_INTERPRETER"] = "1"
    s = ai_budget.settings()
    if not (s["real_ai_enabled"] and s["provider"] == PROVIDER and s["model"] == MODEL
            and s["daily_usd"] >= plan["worst_case_total_usd"] and s["monthly_usd"] >= plan["worst_case_total_usd"]):
        raise SystemExit("AI 預算沒有照計畫打開，什麼都沒有送出")
    if done.exists():
        raise SystemExit("這個資料夾已經跑過一次，不再跑")
    import m8d_real_ai_eval as G
    from app.social import ai_writer

    G.Guard.model, G.Guard.limit = MODEL, plan["max_requests"]
    G._install_guards()
    facts = G._carry_learned_facts(MODEL)
    ai_writer.PROVIDER_FACTORY = G._factory
    answers, stopped = {}, ""
    try:
        for c in cases:
            for arm in ARMS:
                approved_request(c, arm, plan)
                G.Guard.new_step(f"{c['id']}:{arm}")
                r = ask(arm, c)
                answers[(c["id"], arm)] = {"ok": r["ok"], "proposal": r["proposal"], "reason": r["reason"],
                                           "meta": r.get("meta"), "raw": r.get("raw")}
                meta = r.get("meta") or {}
                if r["reason"] in ("response_schema_invalid", "model_changed", "ai_failed") or meta.get("estimated"):
                    stopped = f"{c['id']}:{arm}:{r['reason'] or 'usage_not_reported'}"
                    break
            if stopped:
                break
    finally:
        ai_budget.update(real_ai_enabled=False, daily_usd=0, monthly_usd=0)
    scored = score(cases, answers)
    out = {"milestone": MILESTONE, "model": MODEL, "plan_sha256": J._sha(PLAN), "requests_sent": G.Guard.sent,
           "stopped": stopped, "learned_facts": facts,
           "answers": [{"id": k[0], "arm": k[1], **v} for k, v in answers.items()], **scored,
           "calls": G.CALLS, "ai_budget_after": ai_budget.settings()}
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


# ── rehearsal: the real send path, Google replaced by a local fake ──────────────────────
def rehearse() -> dict:
    """With no network and no budget switched on anywhere: the approved plan lets exactly one request
    out per case and arm (48), each word for word the approved one and with that arm's output cap;
    a 49th, a second send in a step, a retry after 503 / 429, a resend without the thinking setting,
    another model and a request after one with no reported usage are all stopped. No case is scored
    and no gold answer is read."""
    import socket
    import time

    import httpx

    import fake_gemini
    import m8d_real_ai_eval as G
    from app.providers import http_client_factory, provider_config
    from app.runtime import ai_budget
    from app.social import ai_writer

    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    cases, _ = outbound_cases()
    if J._canonical_sha(_sent_only(cases)) != plan["outbound_sent_fields_sha256"]:
        raise SystemExit("送出用的題目副本和計畫不一樣，先重建計畫")

    def no_socket(*a, **k):
        raise OSError("演練不連網路")
    socket.socket.connect = no_socket
    socket.create_connection = no_socket
    state = {"real_ai_enabled": True, "provider": PROVIDER, "model": MODEL, "usage_unverified": False,
             "daily_usd": plan["worst_case_total_usd"], "monthly_usd": plan["worst_case_total_usd"]}
    ledger: list = []
    ai_budget.settings = lambda: {**ai_budget.DEFAULTS, **state}
    ai_budget._ledger = lambda: list(ledger)

    def record(*, provider, model, usage, purpose, simulated=False, est_input_tokens=0, est_output_tokens=0,
               ref="", stand_in=False):
        usage = usage or {}
        tin, tout = usage.get("promptTokenCount"), usage.get("candidatesTokenCount")
        reported = bool(tin or tout)
        if reported:
            tin, tout = int(tin or 0), int(tout or 0) + int(usage.get("thoughtsTokenCount") or 0)
        else:
            tin, tout = est_input_tokens, est_output_tokens
        e = {"at": time.time(), "model": model, "input_tokens": tin, "output_tokens": tout,
             "usd": float(ai_budget.cost(model, tin, tout) or 0), "estimated": not reported}
        ledger.append(e)
        if not reported:
            state["usage_unverified"] = True
        return e
    ai_budget.record = record
    provider_config.get_active_key = lambda name: "rehearsal-not-a-key"
    os.environ["XIAOYAN_MODEL_INTERPRETER"] = "1"
    hits: list[dict] = []
    mode = {"v": "ok"}
    rows = {(r["id"], r["arm"]): r for r in plan["rows"]}
    answer = {"S": {"kind": "unclear", "ambiguities": ["演練"], "record": {"noun": "", "identifiers": []},
                    "requests": [], "prohibitions": []},
              "G": {"kind": "unclear", "steps": []}}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        cfg = body.get("generationConfig") or {}
        sent_user = "".join(pt.get("text", "") for m in body.get("contents", []) for pt in m.get("parts", []))
        sys_part = body.get("system_instruction") or body.get("systemInstruction") or {}
        sent_system = "".join(pt.get("text", "") for pt in sys_part.get("parts", []))
        step = G.Guard.step
        cid, _, arm = step.partition(":")
        hits.append({"step": step, "model_in_url": request.url.path.split("/models/")[-1].split(":")[0],
                     "max_output_tokens": cfg.get("maxOutputTokens"), "thinking": cfg.get("thinkingConfig"),
                     "response_schema": "responseSchema" in cfg, "tools": bool(body.get("tools")),
                     "user_is_approved": sent_user == (rows.get((cid, arm)) or {}).get("user"),
                     "system_is_approved": sent_system == plan["system_prompts"].get(arm),
                     "cap_is_the_arms": cfg.get("maxOutputTokens") == plan["output_cap_per_arm"].get(arm),
                     "personal_data": sum(J.fictional_check([{"u": sent_user}]).values())})
        refused = fake_gemini.refusal(body, refuses_thinking_budget=mode["v"] == "thinking")
        hits[-1]["refused_like_google"] = (refused or {}).get("message")
        if refused is not None and mode["v"] != "thinking":
            return httpx.Response(400, json={"error": refused})
        if mode["v"] == "busy":
            return httpx.Response(503, json={"error": {"code": 503, "status": "UNAVAILABLE", "message": "overloaded"}})
        if mode["v"] == "minute":
            return httpx.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota",
                                                       "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                                                    "retryDelay": "1s"}]}})
        if mode["v"] == "thinking":
            return httpx.Response(400, json={"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                       "message": "Thinking budget is not supported for this model."}})
        chunk = {"candidates": [{"content": {"parts": [{"text": json.dumps(answer.get(arm) or answer["G"])}]},
                                 "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 30}}
        return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n", headers={"content-type": "text/event-stream"})

    http_client_factory.make_httpx_client = lambda *a, **k: httpx.Client(transport=httpx.MockTransport(handler))
    G.Guard.model, G.Guard.limit, G.Guard.sent, G.Guard.log = MODEL, plan["max_requests"], 0, []
    G._install_guards()
    facts = G._carry_learned_facts(MODEL)
    ai_writer.PROVIDER_FACTORY = G._factory
    out: dict = {"learned_facts": facts}
    per = []
    for c in cases:
        for arm in ARMS:
            approved_request(c, arm, plan)
            G.Guard.new_step(f"{c['id']}:{arm}")
            before = len(hits)
            r = ask(arm, c)
            per.append({"id": c["id"], "arm": arm, "ok": r["ok"], "reason": r["reason"], "reached": len(hits) - before})
    first = hits[:]
    out["approved_requests"] = {
        "planned": plan["max_requests"], "answered": sum(x["ok"] for x in per), "reaching_google": len(first),
        "guard_counted": G.Guard.sent, "one_per_case_and_arm": all(x["reached"] == 1 for x in per),
        "all_to_the_approved_model": all(h["model_in_url"] == MODEL for h in first),
        "every_request_word_for_word_approved": all(h["user_is_approved"] and h["system_is_approved"] for h in first),
        "each_arms_output_cap": all(h["cap_is_the_arms"] for h in first),
        "max_output_tokens_seen": sorted({h["max_output_tokens"] for h in first}),
        "thinking_config_sent": sorted({json.dumps(h["thinking"]) for h in first}),
        "native_json_schema": all(h["response_schema"] for h in first), "tools_sent": any(h["tools"] for h in first),
        "refused_like_google": sum(1 for h in first if h.get("refused_like_google")),
        "personal_data_in_requests": sum(h["personal_data"] for h in first),
        "budget_used_usd_at_fake_usage": round(sum(e["usd"] for e in ledger), 6)}

    def blocked(label, fn):
        before, sent_before = len(hits), G.Guard.sent
        try:
            r = fn()
            res = {"ok": r.get("ok"), "reason": r.get("reason")} if isinstance(r, dict) else {"ok": True}
        except Exception as exc:  # noqa: BLE001 - recorded as the outcome
            res = {"ok": False, "reason": f"{type(exc).__name__}: {str(exc)[:120]}"}
        res.update(reached_google=len(hits) - before, guard_counted=G.Guard.sent - sent_before)
        out[label] = res

    G.Guard.new_step("extra:S")
    blocked("one_more_request", lambda: ask("S", cases[0]))
    G.Guard.limit, G.Guard.sent = plan["max_requests"] + 10, 0
    state["usage_unverified"] = False
    G.Guard.new_step(f"{cases[0]['id']}:S")
    ask("S", cases[0])
    blocked("second_send_in_the_same_step", lambda: ask("S", cases[0]))
    for label, m in (("busy_503_not_retried", "busy"), ("minute_429_not_retried", "minute"),
                     ("thinking_400_not_resent", "thinking")):
        mode["v"] = m
        state["usage_unverified"] = False
        G.Guard.new_step(f"{label}:S")
        blocked(label, lambda: ask("S", cases[0]))
    mode["v"] = "ok"
    state["usage_unverified"] = False
    blocked("other_model_provider", lambda: G._factory(PROVIDER, "gemini-3.8-flash"))
    state["usage_unverified"] = True
    G.Guard.new_step("after_unreported_usage:S")
    blocked("after_unreported_usage", lambda: ask("S", cases[1]))
    budget_dir = REHEARSAL / "ai_budget"
    out["budget_files_in_rehearsal_folder"] = sorted(x.name for x in budget_dir.glob("*")) if budget_dir.exists() else []
    out["total_requests_reaching_google"] = len(hits)
    return out


def main() -> None:
    _env()
    J.block_execution()
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--approve", default="")
    ap.add_argument("--rehearse", action="store_true")
    a = ap.parse_args()
    from app.runtime import ai_budget

    if a.rehearse:
        out = rehearse()
        REHEARSAL.mkdir(parents=True, exist_ok=True)
        (REHEARSAL / "rehearsal.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    if not a.run:
        plan = build_plan()
        PLAN.parent.mkdir(parents=True, exist_ok=True)
        PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: plan[k] for k in ("model", "max_requests", "output_cap_per_arm", "worst_case_by_arm_usd",
                                              "worst_case_total_usd", "proposed_budget_usd", "fictional_check_counts")},
                         ensure_ascii=False))
        print("frozen:", json.dumps(plan["frozen"]))
        print("plan sha256 (approval code):", J._sha(PLAN))
        assert not ai_budget.settings()["real_ai_enabled"], "planning never switches AI on"
        return
    out = run(a.approve)
    print(json.dumps({"requests_sent": out["requests_sent"], "stopped": out["stopped"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
