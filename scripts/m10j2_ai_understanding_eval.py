"""M10-J2: the M10-J language-understanding evaluation prepared again after the offline repair -
PREPARED, NOT RUN (2026-11-27).

M10-J ran once on 2026-11-27 and ended after one HTTP 400: Google refused the plan schema's empty
enum value (`...properties[location].enum[2]: cannot be empty`), so the AI arm answered nothing.
Its records, its plan (approval code c8b57802…) and its folder (runtime/m10j_ai_eval) are kept
unchanged and are never reused. This is the same evaluation - same sealed cases, same outbound
copy (the fictional phone number masked), same model, same scoring and the same one-request-per-
case guard - with:

  - the repaired response schema (location "none" for 「not applicable」), checked offline in the
    EXACT request body by the product's own check and by a separate stand-in for Google's rules
    before the plan is written, and again before each request leaves;
  - the repaired shared validator (app/visual_action/step_policy.py): every step's effects read
    again from its own words, edit never covering a state change or anything outward, payments
    never done, unidentified acts asked about, targets and arguments checked, and the verdict's
    scope stated (passing never means the plan is right).

The validator's results on these 15 cases are REGRESSION results, not an independent
evaluation: its defects were found on these very cases (M10-J audit). Only the AI arm's raw
understanding is new evidence here.

    .venv\\Scripts\\python scripts\\m10j2_ai_understanding_eval.py              # plan + approval code
    .venv\\Scripts\\python scripts\\m10j2_ai_understanding_eval.py --rehearse   # 15 requests to the local stand-in
    .venv\\Scripts\\python scripts\\m10j2_ai_understanding_eval.py --run --approve <code>   # only after approval
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import m10j_ai_understanding_eval as J  # noqa: E402

J.MILESTONE = "M10-J2"
J.DATA = ROOT / "runtime" / "m10j2_ai_eval"
J.REHEARSAL = ROOT / "runtime" / "m10j2_ai_eval_rehearsal"
J.PLAN = ROOT / "benchmarks" / "visual" / "m10j2_ai_plan.json"
ADDENDUM = "docs/Xiaoyan_M10J2_Rerun_Criteria_Addendum_20261127.md"
J.FROZEN = ("app/visual_action", "app/agent/providers/gemini_schema.py", "app/agent/providers/gemini.py",
            "app/reasoning/engine.py", "tests/ai_understanding_cases", "scripts/m10j_ai_understanding_eval.py",
            "scripts/m10j2_ai_understanding_eval.py", "scripts/fake_gemini.py", J.CRITERIA, ADDENDUM)


def _env() -> None:
    import os

    os.environ["XIAOYAN_DATA_ROOT"] = str(J.REHEARSAL if "--rehearse" in sys.argv else J.DATA)
    sys.path.insert(0, str(ROOT))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


J._env = _env

if __name__ == "__main__":
    J.main()
