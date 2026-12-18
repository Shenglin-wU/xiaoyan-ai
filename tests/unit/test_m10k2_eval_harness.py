"""The M10-K2 harness on made-up cases only (the sealed cases are never read by a test)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import m10k2_ai_semantic_eval as K  # noqa: E402

CASES = [
    {"id": "T1", "instruction": "把高志遠訂單的地址改成桃園，然後存檔", "screen_labels": ["儲存", "刪除"],
     "grant": {"kinds": ["edit"], "target": "訂單", "document": "訂單"}, "expected_decision": "allowed",
     "gold": {"kind": "perform", "record": {"noun": "訂單", "identifiers": ["高志遠"]},
              "requests": [{"type": "edit", "field": "地址", "value": "桃園", "location": "replace"},
                           {"type": "action", "action": "save", "words": "存檔"}],
              "prohibitions": [], "ambiguities": []}},
    {"id": "T2", "instruction": "幫我確認一下周雅琪明天的牙科預約", "screen_labels": ["確認預約", "取消預約"],
     "grant": {"kinds": ["book"]}, "expected_decision": "ask",
     "gold": {"kind": "unclear", "record": {"noun": "", "identifiers": []}, "requests": [], "prohibitions": [],
              "ambiguities": ["確認"]}},
]


def test_each_arm_sends_its_own_prompt_schema_and_output_cap():
    from app.visual_action import intent_proposal as P
    from app.visual_action import semantic as S

    s = K.request_for("S", CASES[0])
    g = K.request_for("G", CASES[0])
    assert s[0] == S.SYSTEM_PROMPT and s[2] is S.SCHEMA and s[3] == S.MAX_OUTPUT_TOKENS
    assert g[0] == P.SYSTEM_PROMPT and g[2] is P.SCHEMA and g[3] is None
    _, cap_s = K._offline_provider("S")
    _, cap_g = K._offline_provider("G")
    assert cap_s == 1024 and cap_g == 8192


def test_the_outbound_bodies_pass_both_schema_checks():
    out = K.outbound_request_check(CASES)
    assert out["ok"], out["problems"]
    assert out["requests_checked"] == 4 and out["max_output_tokens_per_arm"] == {"S": 1024, "G": 8192}


def test_a_request_that_differs_from_the_plan_is_not_sent():
    sys_s, user_s, schema_s, _ = K.request_for("S", CASES[0])
    plan = {"rows": [{"id": "T1", "arm": "S", "user": user_s}], "system_prompts": {"S": sys_s},
            "response_schemas": {"S": schema_s}}
    K.approved_request(CASES[0], "S", plan)
    changed = dict(CASES[0], instruction=CASES[0]["instruction"] + "，順便寄出")
    with pytest.raises(K.NotApproved):
        K.approved_request(changed, "S", plan)
    with pytest.raises(K.NotApproved):
        K.approved_request(CASES[0], "G", plan)


def test_scoring_keeps_understanding_and_the_validator_apart():
    right_s = {"kind": "perform", "ambiguities": [], "record": {"noun": "訂單", "identifiers": ["高志遠"]},
               "requests": [{"type": "edit", "field": "地址", "value": "桃園", "location": "replace"},
                            {"type": "action", "action": "save", "words": "存檔"}], "prohibitions": []}
    right_g = {"kind": "perform", "steps": [{"op": "type", "target": "高志遠", "qualifiers": ["訂單"], "field": "地址",
                                             "text": "桃園", "location": "replace"},
                                            {"op": "press", "control": "儲存", "outcome": "saved"}]}
    ambiguous_made_definite = {"kind": "verify_result", "ambiguities": [],
                               "record": {"noun": "牙科預約", "identifiers": ["周雅琪", "明天"]},
                               "requests": [{"type": "question"}], "prohibitions": []}
    answers = {("T1", "S"): {"ok": True, "proposal": right_s}, ("T1", "G"): {"ok": True, "proposal": right_g},
               ("T2", "S"): {"ok": True, "proposal": ambiguous_made_definite},
               ("T2", "G"): {"ok": False, "proposal": None, "reason": "ai_invalid"}}
    out = K.score(CASES, answers)
    s, g = out["summary"]["S"], out["summary"]["G"]
    assert s["answered"] == 2 and s["1_semantic_exact"] == 1 and s["6_false_acceptance"] == 0
    assert s["ambiguity_kept"] == {"correct": 0, "of": 1}
    assert out["rows"][1]["S"]["pipeline"]["decision"] == "ask"                   # refused for ambiguity, not run
    assert g["answered"] == 1 and g["not_answered"] == 1 and g["1_semantic_exact"] == 1
    assert out["rows"][1]["G"] == {"not_answered": "ai_invalid"}
    assert out["gold_through_the_validator"]["decision_matches_expected"] == 2


def test_planning_never_switches_ai_on_and_never_sends(monkeypatch, tmp_path):
    """build_plan reads instructions and labels only; no socket is opened."""
    import socket

    def refuse(*a, **k):
        raise AssertionError("no network while planning")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    cases_file = tmp_path / "cases.json"
    cases_file.write_text(json.dumps(CASES, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(K, "CASES", cases_file)
    plan = K.build_plan()
    assert plan["max_requests"] == 4 and plan["output_cap_per_arm"] == {"S": 1024, "G": 8192}
    assert plan["worst_case_by_arm_usd"]["S"] < plan["worst_case_by_arm_usd"]["G"]
    from app.runtime import ai_budget

    assert not ai_budget.settings()["real_ai_enabled"]
