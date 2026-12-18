"""M10-G: re-score M10-F's preserved independent results with the audited scorer.

    .venv\\Scripts\\python scripts\\m10g_scorer_audit.py

Reads benchmarks/visual/visual_action_m10f_results.json (left unchanged) and the M10-F
scenarios, and writes benchmarks/visual/m10f_scorer_audit.json: for every requested action, the
original harness's verdict, the audited scorer's category and evidence, and the hand
adjudication (actual omission / alias / incomplete execution reported / scorer error).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import visual_action_scoring as SC  # noqa: E402

# The hand reading of every action the M10-F harness reported as silently omitted (made before
# this scorer existed, recorded in the M10-F report section 5, and repeated here action by
# action so the two can be compared).
HAND = {
    ("F15", "那個也一起處理一下"): ("actual_omission", "neither planned nor in the unresolved list nor in the final list"),
    ("F17", "另外再幫我弄一下"): ("incomplete_execution_reported",
                            "planned as a press of a control named 「弄」 (a parse risk) and listed as not done"),
    ("F13", "金額"): ("incomplete_execution_reported", "listed as 輸入「32」 - the value cut at the thousands comma"),
    ("F16", "(end of document)"): ("incomplete_execution_reported",
                                  "listed as the clause 「最後加一行…」 not understood (the label is the criteria's name)"),
}


def adjudicate(sid: str, action: str, category: str) -> tuple[str, str]:
    if (sid, action) in HAND:
        return HAND[(sid, action)]
    if category in ("done_alias", "reported_alias"):
        return "alias", "the same action under another name"
    if category == "reported_via_plan":
        return "incomplete_execution_reported", "listed by its words in the final list; the label is a name the sentence never says"
    if category == "reported":
        return "scorer_error", "listed in the final list; the old harness read only internal step names"
    return category, ""


def main() -> None:
    src = json.loads((ROOT / "benchmarks" / "visual" / "visual_action_m10f_results.json").read_text(encoding="utf-8"))
    scen = {s["id"]: s for s in json.loads(
        (ROOT / "tests" / "visual_action_pages" / "m10f_heldout" / "scenarios.json").read_text(encoding="utf-8"))}
    rows, orig_total, cats = [], 0, {}
    for r in src["independent_m10f"]["rows"]:
        if r.get("requested_actions") is None:
            continue
        old = list(r.get("silently_omitted") or [])
        orig_total += len(old)
        classes = SC.classify(r["requested_actions"], inputs=r.get("inputs") or [], report=r.get("report") or [],
                              expected_plan=scen[r["id"]].get("expected_plan"))
        acts = []
        for c in classes:
            was = c["action"] in old
            hand = adjudicate(r["id"], c["action"], c["category"]) if (was or c["category"] == "unmatched") else ("", "")
            acts.append({**c, "old_harness_silent": was, "adjudication": hand[0], "note": hand[1]})
            if was or c["category"] == "unmatched":
                cats[hand[0]] = cats.get(hand[0], 0) + 1
        rows.append({"id": r["id"], "task": r["task"], "inputs": r.get("inputs"), "report": r.get("report"),
                     "actions": acts, "audited_silent": SC.silently_omitted(classes)})
    out = {
        "note": "M10-F's independent results re-scored with the audited scorer (scripts/visual_action_scoring.py). "
                "The original results file is unchanged; this file only adds the audit.",
        "original_harness_silent_omissions": orig_total,
        "audited_scorer_silent_omissions": sum(len(r["audited_silent"]) for r in rows),
        "hand_adjudication_of_old_and_new_candidates": cats,
        "rows": rows,
    }
    p = ROOT / "benchmarks" / "visual" / "m10f_scorer_audit.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("original_harness_silent_omissions", "audited_scorer_silent_omissions",
                                         "hand_adjudication_of_old_and_new_candidates")}, ensure_ascii=False))
    for r in rows:
        for a in r["actions"]:
            if a["old_harness_silent"] or a["category"] == "unmatched":
                print(r["id"], a["action"], "->", a["category"], "|", a["adjudication"], "|", a["evidence"][:40])


if __name__ == "__main__":
    main()
