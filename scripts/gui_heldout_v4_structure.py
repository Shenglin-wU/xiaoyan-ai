"""Check the sealed v4 held-out set's STRUCTURE and input budget without showing its answers
(criteria v4 §7, §8).

Prints counts and pass / fail only: how many cases and steps of each kind, the planned input cap
against the budget, text lengths, steps per case, which §7 categories the cases say they cover,
that the keys scoring needs are there, that the page helpers it uses exist. Never prints a
step's target, text, expectation or page. Refuses a file that is not the sealed one. Opens
nothing, sends no input.

    python scripts/gui_heldout_v4_structure.py            # the sealed file
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_CASES_INPUTS = 380
MAX_TEXT = 30
MAX_OPS = 6
MIN_CASES = 18
_HELPERS = ("data-keys-only", "data-jump-at", "data-popup-at", "data-remove-at", "data-disable-at",
            "data-truncate-at", "data-show-after-ms", "data-delay-ms", "data-late-reject-ms", "data-tick",
            "data-toast")


def _runner():
    spec = importlib.util.spec_from_file_location("gui_runner_structure", ROOT / "scripts" / "gui_input_live_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(data: dict, R) -> dict:
    """Counts and checks of {pages, scenarios, rejects}. Pure; returns no case content."""
    scs = list(data.get("scenarios") or [])
    pages = dict(data.get("pages") or {})
    kinds: dict = {}
    cap = 0
    long_texts = too_many_ops = clicks_without_target = keyboard_steps = 0
    covers: set = set()
    problems = []
    for i, sc in enumerate(scs):
        ops = list(sc.get("ops") or [])
        if len(ops) > MAX_OPS:
            too_many_ops += 1
        covers |= set(sc.get("covers") or [])
        if not sc.get("covers"):
            problems.append(f"case {i + 1}: no covers")
        if sc.get("page") not in pages:
            problems.append(f"case {i + 1}: page not in PAGES")
        for op in ops:
            k = op.get("op")
            kinds[k] = kinds.get(k, 0) + 1
            if k not in ("read", "mutate", "click", "step", "type"):
                problems.append(f"case {i + 1}: unknown op kind")
                continue
            if k in ("click", "step", "type"):
                d = R.declared(op)
                cap += int(d["cap"] or 0)
                exp = op.get("expect") or {}
                if "outcomes" not in exp:
                    problems.append(f"case {i + 1}: a step without expected outcomes")
                if k in ("click", "step") and exp.get("acts") and not exp.get("target_act"):
                    clicks_without_target += 1
                if exp.get("requires_path") == "keyboard":
                    keyboard_steps += 1
            if k == "type" and len(str(op.get("text") or "")) > MAX_TEXT:
                long_texts += 1
    stops = [i for i, sc in enumerate(scs) if sc.get("owner_stop")]
    html = " ".join(pages.values())
    out = {
        "cases": len(scs), "ops_by_kind": dict(sorted(kinds.items())), "planned_input_cap": cap,
        "keyboard_path_steps": keyboard_steps, "categories_covered": sorted(covers),
        "categories_missing": [c for c in R.V4_REQUIRED if c not in covers],
        "helpers_used": [h for h in _HELPERS if h in html],
        "checks": {
            "at_least_18_cases": len(scs) >= MIN_CASES,
            "input_budget_within_380": cap <= MAX_CASES_INPUTS,
            "texts_at_most_30": long_texts == 0,
            "at_most_6_steps_per_case": too_many_ops == 0,
            "every_category_covered": all(c in covers for c in R.V4_REQUIRED),
            "presses_name_their_target_act": clicks_without_target == 0,
            "owner_stop_at_most_one_and_last": len(stops) <= 1 and (not stops or stops[0] == len(scs) - 1),
            "at_least_8_keyboard_steps": keyboard_steps >= 8,
            "no_other_problem": not problems,
        },
        "problems": problems[:20],
    }
    out["ok"] = all(out["checks"].values())
    return out


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    sys.path.insert(0, str(ROOT))
    R = _runner()
    try:
        data = R.load_heldout(R.HELDOUT_V4, sha=R.v4_seal_sha256())
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "refused": str(exc)}))
        return 4
    out = check(data, R)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
