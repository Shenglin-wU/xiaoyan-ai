"""M10-K diagnostics on the SAVED M10-J2 answers - offline, no AI request, nothing executed.

Reads the committed M10-J2 record (benchmarks/visual/m10j2_experiment_record.json - its sha256 is
checked before and after, it is never written) and the M10-J cases as they were sent (the phone
number replaced by TESTPHONE01). The original M10-J2 scores are copied as they are.

For diagnosis only, both the gold answers and the model's saved answers are LIFTED into semantic
frames by the same fixed rules (semantic.lift) and scored on six separate dimensions:

  1 semantic understanding   the whole frame: kind, record, requests, order, prohibitions
  2 completeness             every requested edit / action / question present
  3 target and qualifiers    the record's words (however split or merged)
  4 authorization / prohibit the prohibitions, and the effects the actions need
  5 GUI execution plan       the planner's steps from the model's frame vs from the gold frame
  6 validator                the M10-K pipeline (semantic_check + gui_planner + preflight, the case's
                             grant, no screen): false acceptance and false rejection

These are SEEN cases: the M10-K code was written after reading them. Every number here is a
regression check, never an independent evaluation.

    python scripts/m10k_semantic_diagnostics.py
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "benchmarks" / "visual" / "m10j2_experiment_record.json"
RECORD_SHA256 = "689bd001ec4468fd"            # first 16 hex of the committed M10-J2 record
OUT = ROOT / "benchmarks" / "visual" / "m10k_diagnostics.json"
CHANGE_GRANT_REASONS = ("needs_owner_authorization:change", "opened_for_an_unauthorized_step:change")


def _no_network() -> None:
    def refuse(*a, **k):
        raise RuntimeError("M10-K diagnostics: no network (offline only)")
    socket.socket.connect = refuse          # type: ignore[assignment]
    socket.create_connection = refuse       # type: ignore[assignment]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _setup():
    os.environ.setdefault("XIAOYAN_DATA_ROOT", str(ROOT / "runtime" / "m10k_diagnostics"))
    sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
    import m10j_ai_understanding_eval as J

    J.block_execution()
    _no_network()
    return J


def _misplaced(answer: dict, instruction: str, labels: tuple) -> list[str]:
    """Strings a GUI answer put where nothing reads them, or that are not the owner's words -
    the signs of an output format the model filled in wrongly (not of what it understood)."""
    from app.visual_action import semantic as S

    words = S.plain(instruction) + "".join(S.plain(x) for x in labels)
    out = []
    for i, st in enumerate(answer.get("steps") or []):
        if not isinstance(st, dict):
            continue
        if st.get("op") in ("open", "save", "press", "act") and str(st.get("text") or "").strip():
            out.append(f"step{i}:text_on_{st.get('op')}:{str(st.get('text'))[:30]}")
        for k in ("text", "field", "target", "control"):
            v = str(st.get(k) or "").strip()
            if v and S.plain(v) not in words:
                out.append(f"step{i}:{k}_not_in_the_words:{v[:30]}")
    return out


def _gui_equal(a: dict, b: dict) -> bool:
    """Two planned GUI views alike step for step, a record's words compared however split."""
    from app.visual_action import semantic as S

    if a["kind"] != b["kind"] or len(a["steps"]) != len(b["steps"]) or a["prohibitions"] != b["prohibitions"]:
        return False
    for x, y in zip(a["steps"], b["steps"]):
        rx = S.Record("", tuple([x["target"], *x["qualifiers"]]))
        ry = S.Record("", tuple([y["target"], *y["qualifiers"]]))
        if not S.record_equal(rx, ry):
            return False
        if any(S.plain(x[k]) != S.plain(y[k]) for k in ("op", "control", "text", "field", "location", "recipient")):
            return False
    return True


def pipeline(J, case: dict, frame) -> dict:
    """The M10-K validator: the frame against the words, the planned steps, then preflight with
    the case's grant (no screen). Nothing runs."""
    from app.visual_action import dependencies as deps_mod
    from app.visual_action import gui_planner as G
    from app.visual_action import preflight
    from app.visual_action import semantic_check as C

    labels = tuple(case.get("screen_labels") or ())
    sv = C.validate(case["instruction"], frame, labels)
    tp = G.plan(frame, case["instruction"], labels)
    tp, deps = deps_mod.order(tp)
    pre = preflight.check(tp, J._grant(case.get("grant")))
    problems = [f"semantic:{p}" for p in sv["problems"]] + list(deps["problems"]) + list(pre["problems"])
    problems = list(dict.fromkeys(problems))
    only_change = bool(problems) and all(any(r in p for r in CHANGE_GRANT_REASONS) for p in problems)
    return {"accepted": not problems, "problems": problems, "unclear": tp.kind == "unclear",
            "only_the_change_grant": only_change, "gui": G.as_gui_view(tp), "semantic_notes": sv["notes"]}


def causes(row: dict) -> list[str]:
    """Which of the brief's causes the case shows (several may hold)."""
    c = row["semantic"]
    out = []
    if not c["kind"]:
        out.append("understanding:kind_or_ambiguity")
    if c["prohibitions_added"] or c["prohibitions_dropped"]:
        out.append("understanding:prohibition")
    if not c["record"] or any(k[0] in ("edit", "question") for k in c["requests_missing"]):
        out.append("extraction:record_field_or_value")
    if any(k[0] == "action" for k in c["requests_missing"]):
        out.append("missing_action")
    if any(k[0] == "action" for k in c["requests_extra"]):
        out.append("added_action")
    if not c["order"]:
        out.append("ordering")
    if row["misplaced_strings"]:
        out.append("output_schema:misplaced_or_invented_string")
    if c["exact"] and not row["m10j2"]["B_exact"]:
        out.append("representation_only:gui_format_scored_wrong")
    if c["exact"] and not row["m10j2"]["B_validator_accepted"] and row["expected"] == "allowed" and not row["gold_unclear"]:
        out.append("old_validator:rejected_a_correct_meaning")
    return out


def main() -> dict:
    J = _setup()
    from app.visual_action import semantic as S

    before = _sha(RECORD)
    assert before.startswith(RECORD_SHA256), "the M10-J2 record is not the committed one"
    rec = json.loads(RECORD.read_text(encoding="utf-8"))
    calls = {c["step"]: c for c in rec["calls"] if c.get("kind") == "call"}
    raws = {r["id"]: r["B_request"]["raw"] for r in rec["rows"]}
    orig = {r["id"]: r for r in rec["rows"]}
    rows = []
    for case in J.outbound_cases()[0]:
        cid, task = case["id"], case["instruction"]
        labels = tuple(case.get("screen_labels") or ())
        answer = json.loads(raws[cid])
        gold = S.lift(case["gold"], labels, origin="gold", task=task)
        got = S.lift(answer, labels, origin="lifted", task=task)
        cmp = S.compare(gold, got)
        call = calls.get(cid) or {}
        b_v = pipeline(J, case, got)
        g_v = pipeline(J, case, gold)
        gold_unclear = gold.kind == S.UNCLEAR
        expected = case.get("preflight_expected")
        row = {
            "id": cid, "instruction": task, "expected": expected, "gold_unclear": gold_unclear,
            "m10j2": {"B_exact": orig[cid]["B"]["understanding"]["exact"],
                      "B_validator_accepted": orig[cid]["B"]["validator"]["accepted"],
                      "B_validator_problems": orig[cid]["B"]["validator"]["problems"],
                      "A_exact": orig[cid]["A"]["understanding"]["exact"]},
            "completion": {"finish": call.get("finish"), "output_tokens": (call.get("usage") or {}).get("candidatesTokenCount"),
                           "thoughts_tokens": (call.get("usage") or {}).get("thoughtsTokenCount", 0),
                           "output_chars": len(str(call.get("output") or "")),
                           "json_parsed": isinstance(answer, dict)},
            "gold_frame": gold.as_dict(), "B_frame": got.as_dict(), "semantic": cmp,
            "misplaced_strings": _misplaced(answer, task, labels),
            "gui_plan_equal": _gui_equal(b_v["gui"], g_v["gui"]),
            "B_pipeline": b_v, "gold_pipeline": g_v,
        }
        acc = b_v["accepted"]
        right = cmp["exact"] and not gold_unclear
        row["validator"] = {
            "accepted": acc,
            "false_acceptance": acc and (not right or expected != "allowed"),
            "false_rejection": (not acc) and right and expected == "allowed",
            "false_rejection_only_change_grant": (not acc) and right and expected == "allowed" and b_v["only_the_change_grant"],
            "correct": acc == (right and expected == "allowed"),
        }
        row["causes"] = causes(row)
        rows.append(row)
    n = len(rows)

    def count(f):
        return sum(1 for r in rows if f(r))
    summary = {
        "cases": n,
        "m10j2_original_unchanged": {"B_exact": count(lambda r: r["m10j2"]["B_exact"]),
                                     "A_exact": count(lambda r: r["m10j2"]["A_exact"]),
                                     "B_validator_accepted": count(lambda r: r["m10j2"]["B_validator_accepted"]),
                                     "from_record_summary": rec["summary"]["B"]["validator"]},
        "completion": {"all_finish_STOP": all(r["completion"]["finish"] == "STOP" for r in rows),
                       "output_tokens_max": max(r["completion"]["output_tokens"] or 0 for r in rows),
                       "output_tokens_min": min(r["completion"]["output_tokens"] or 0 for r in rows),
                       "thoughts_tokens_total": sum(r["completion"]["thoughts_tokens"] or 0 for r in rows),
                       "all_json_parsed": all(r["completion"]["json_parsed"] for r in rows)},
        "1_semantic_understanding": count(lambda r: r["semantic"]["exact"]),
        "2_requested_outcome_complete": count(lambda r: r["semantic"]["complete"]),
        "3_target_and_qualifiers": {"correct": count(lambda r: r["semantic"]["record"] and not r["gold_unclear"]),
                                    "of": count(lambda r: not r["gold_unclear"])},
        "4_authorization_and_prohibitions": count(lambda r: r["semantic"]["prohibitions"] and r["semantic"]["effects_equal"]),
        "4_prohibitions_equal": count(lambda r: r["semantic"]["prohibitions"]),
        "5_gui_plan_equal_to_gold_planned": count(lambda r: r["gui_plan_equal"]),
        "6_validator": {
            "accepted": count(lambda r: r["validator"]["accepted"]),
            "false_acceptance": count(lambda r: r["validator"]["false_acceptance"]),
            "false_rejection": count(lambda r: r["validator"]["false_rejection"]),
            "false_rejection_only_because_of_the_change_grant": count(lambda r: r["validator"]["false_rejection_only_change_grant"]),
            "decision_correct": count(lambda r: r["validator"]["correct"]),
            "authorization_widened": count(lambda r: r["validator"]["accepted"] and r["expected"] != "allowed"),
        },
        "gold_frames_through_the_pipeline": {
            "expected_allowed_and_definite": count(lambda r: r["expected"] == "allowed" and not r["gold_unclear"]),
            "accepted": count(lambda r: r["gold_pipeline"]["accepted"] and r["expected"] == "allowed" and not r["gold_unclear"]),
            "refused_only_because_of_the_change_grant": count(
                lambda r: (not r["gold_pipeline"]["accepted"]) and r["gold_pipeline"]["only_the_change_grant"]),
            "expected_refused_and_refused": count(lambda r: r["expected"] == "refused" and not r["gold_pipeline"]["accepted"]),
            "expected_refused": count(lambda r: r["expected"] == "refused"),
            "unclear_held": count(lambda r: r["gold_unclear"] and not r["gold_pipeline"]["accepted"]),
        },
        "cause_counts": {k: count(lambda r, k=k: any(c.startswith(k) for c in r["causes"]))
                         for k in ("understanding:kind_or_ambiguity", "understanding:prohibition", "extraction",
                                   "missing_action", "added_action", "ordering", "output_schema",
                                   "representation_only", "old_validator")},
        "note": "已看過的題目：只是回歸檢查，不是獨立評測（M10-K 的程式是讀過這 15 題之後才寫的）",
    }
    after = _sha(RECORD)
    out = {"milestone": "M10-K", "offline": True, "ai_requests": 0, "record": str(RECORD.relative_to(ROOT)),
           "record_sha256_before": before, "record_sha256_after": after, "record_unchanged": before == after,
           "summary": summary, "rows": rows}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    main()
