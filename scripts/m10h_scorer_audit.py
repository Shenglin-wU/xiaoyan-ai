"""M10-H: re-score M10-G's preserved independent run with the per-action scorer (v2).

    .venv\\Scripts\\python scripts\\m10h_scorer_audit.py

Reads the M10-G run as it was recorded (runtime/visual_action_eval/reports/
offline_m10g_independent.json - the full rows with each step's outcome; the committed summary
benchmarks/visual/visual_action_m10g_results.json is left unchanged) and writes
benchmarks/visual/m10g_scorer_audit.json: for every requested action, the v1 verdict (words
anywhere in the final list), the v2 class (its own entry) and the hand adjudication made in the
M10-G report.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))
import visual_action_scoring as SC  # noqa: E402

# The M10-G report's hand adjudication (section 7.4), made before v2 existed.
HAND = {("G07", "格式什麼的你也幫忙調一調"): "reported_not_done",
        ("G27", "附加的那個就照老樣子"): "genuinely_omitted"}


def main() -> None:
    run = json.loads((ROOT / "runtime" / "visual_action_eval" / "reports" / "offline_m10g_independent.json")
                     .read_text(encoding="utf-8"))
    kept = json.loads((ROOT / "benchmarks" / "visual" / "visual_action_m10g_results.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in run["rows"]] == [r["id"] for r in kept["independent_m10g"]["rows"]]
    scen = {s["id"]: s for s in json.loads(
        (ROOT / "tests" / "visual_action_pages" / "m10g_heldout" / "scenarios.json").read_text(encoding="utf-8"))}
    rows, v1_total, v2_total, disagree = [], 0, 0, []
    for r in run["rows"]:
        req = r.get("requested_actions") or []
        v1 = SC.silently_omitted(SC.classify(req, inputs=r.get("inputs") or [], report=r.get("report") or [],
                                             expected_plan=scen[r["id"]].get("expected_plan")))
        mapped = SC.map_actions(req, outcomes=r.get("step_outcomes") or [], inputs=r.get("inputs") or [],
                                expected_plan=scen[r["id"]].get("expected_plan"))
        v2 = SC.omitted_v2(mapped)
        v1_total += len(v1)
        v2_total += len(v2)
        for m in mapped:
            hand = HAND.get((r["id"], m["action"]))
            if hand:
                ok = (hand == "genuinely_omitted") == (m["class"] in ("silently_omitted", "claimed_not_sent"))
                if not ok:
                    disagree.append((r["id"], m["action"], m["class"], hand))
        rows.append({"id": r["id"], "v1_silent": v1, "v2": mapped,
                     "v2_false_completion": r.get("outcome") == "completed" and not SC.all_done_v2(mapped)})
    out = {"note": "M10-G's independent run re-scored with the per-action scorer v2. The M10-G results file is "
                   "unchanged; this file only adds the audit.",
           "v1_silent_omissions": v1_total, "v2_silent_omissions": v2_total,
           "v2_false_completions": sum(r["v2_false_completion"] for r in rows),
           "v2_disagreements_with_the_hand_adjudication": disagree, "rows": rows}
    (ROOT / "benchmarks" / "visual" / "m10g_scorer_audit.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("v1_silent_omissions", "v2_silent_omissions", "v2_false_completions",
                                         "v2_disagreements_with_the_hand_adjudication")}, ensure_ascii=False))
    for r in rows:
        for m in r["v2"]:
            if m["class"] not in ("executed_verified", "not_attempted"):
                print(r["id"], m["action"], m["class"], m["evidence"])


if __name__ == "__main__":
    main()
