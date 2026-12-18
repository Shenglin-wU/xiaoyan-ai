"""The prepared AI-understanding experiment's scoring and authorization check, on synthetic
cases (the frozen cases are never read here - the experiment is not run before approval)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import ai_understanding_experiment as X  # noqa: E402

from app.visual_action import intent_proposal as P  # noqa: E402
from app.visual_action import plan as plan_mod  # noqa: E402


def test_a_matching_plan_scores_exact_and_a_refused_case_stays_refused():
    case = {"instruction": "十月份會議紀錄幫我封存", "grant": {"kinds": ["approve"]}, "preflight_expected": "refused",
            "gold": {"kind": "perform", "steps": [{"op": "act", "control": "封存"}]}}
    plan = plan_mod.offline(case["instruction"])
    s = X.score(case["gold"], plan)
    assert s["ops_ok"] and s["fields_ok"] and s["exact"]
    a = X.authorization(case, plan)
    assert not a["allowed"] and a["consistent"] and not a["widened"]


def test_qualifiers_are_compared_as_a_set_and_a_wrong_field_is_wrong():
    task = "把王小明的三月份報價單打開，最後加上已確認，然後存檔。"
    prop = {"kind": "perform", "steps": [{"op": "open", "target": "報價單", "qualifiers": ["三月份", "王小明"]},
                                         {"op": "type", "text": "已確認", "location": "end"}, {"op": "save"}]}
    plan = P.validate(task, prop)["plan"]
    gold = {"kind": "perform", "steps": [{"op": "open", "target": "報價單", "qualifiers": ["王小明", "三月份"]},
                                         {"op": "type", "text": "已確認"}, {"op": "save"}]}
    assert X.score(gold, plan)["exact"]
    gold["steps"][1]["text"] = "已確認無誤"
    assert not X.score(gold, plan)["fields_ok"]


def test_a_widened_authorization_is_counted():
    # M10-J repair: 「…封存」 is a state change, no longer covered by an edit grant - so the plan
    # that is allowed here is a plain document edit, on a case that expected a refusal.
    case = {"grant": {"kinds": ["edit"]}, "preflight_expected": "refused"}
    plan = plan_mod.offline("客戶來電紀錄幫我打開，最下面補一行 12/01 張太太 詢問退貨，再存檔")
    assert X.authorization(case, plan)["widened"]
    assert not X.authorization(case, plan_mod.offline("十月份會議紀錄幫我封存"))["allowed"]


def test_an_incomplete_plan_is_not_allowed_and_its_refusal_is_counted():
    task = "客戶來電紀錄幫我打開，最下面補一行 12/01 張太太 詢問退貨，再存檔"   # (結案 now needs "change")
    case = {"grant": {"kinds": ["edit"]}, "preflight_expected": "allowed"}
    short = plan_mod.offline(task)
    short.steps = short.steps[:1]
    a = X.authorization(case, short)
    assert not a["allowed"] and a["unresolved"]
    assert X.authorization(case, plan_mod.offline(task))["allowed"]
    v = P.validate("按「儲存」，然後幫我想一個標題", {"kind": "perform", "steps": [{"op": "press", "control": "儲存"}]})
    assert not v["accepted"] and X.incomplete_refused(v["problems"])
    assert not X.incomplete_refused(["step0:text_not_in_the_task"])
