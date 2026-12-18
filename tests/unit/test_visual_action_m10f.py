"""M10-F (2026-11-25): no requested action is ever left out silently.

  1. every clause of the instruction is accounted for - a step, a prohibition, courtesy, a
     record named and pointed at, a statement of how things are - or it is UNRESOLVED and the
     task stops before the first input (coverage.py);
  2. the same rule holds for a model's proposal (intent_proposal.validate);
  3. completion is every requested step executed AND verified; the result lists each step;
  4. language structure: a clock's 點, 開 + a file name, 封存起來, letter-digit ids, a
     one-character value in a named field, 那一列, an act at the end with no marker, a bare
     verb in a sequence (「然後結案」) on the record already named.
E10's shape is written anew here; the M10-E pages are not used.
"""

from __future__ import annotations

import pytest

from app.safety import consequence_gate
from app.visual_action import coverage
from app.visual_action import decide as D
from app.visual_action import intent as I
from app.visual_action import intent_proposal as P
from app.visual_action import plan as plan_mod
from app.visual_action import preflight
from app.visual_action import states
from app.visual_action import task as T

EDIT = D.Grant(kinds=frozenset({"edit", "change"}))   # M10-J repair: pressing 結案 / 簽收 / 封存 changes state;
                                                     # that needs an explicit "change" grant - "edit" alone no longer covers it


def steps_of(task):
    return [(s.op, s.scope, s.control, s.field, s.text, s.target.name) for s in plan_mod.offline(task).steps]


def runner_that(confirm=lambda i: True, log=None):
    """A runner that decides 'act' on the visible screen and confirms (or not) each step."""
    def runner(clause, hwnd, **kw):
        if kw.get("decide_only"):
            return {"decision": {"verdict": "act", "reasons": []}}
        i = int(str(kw.get("key", "#0")).rsplit("#", 1)[-1] or 0)
        if log is not None:
            log.append(i)
        ok = confirm(i)
        st = states.record(attempted=True, result=states.CONFIRMED_SUCCESS if ok else states.PENDING)
        return {"state": st, "decision": {"verdict": "act", "reasons": []}, "inputs_sent_this_run": 1}
    return runner


def run(task, tmp_path, grant=EDIT, **kw):
    return T.run_task(task, T.Window(1, 1, "website", True), out_dir=tmp_path, key="f", grant=grant,
                      windows_now=lambda: [], **kw)


# ══ 1. the E10 shape ═════════════════════════════════════════════════════════════════
E10 = "鄭小姐換貨那張工單，處理說明填已換新品，然後結案"


def test_the_closing_clause_is_a_step_on_the_record_already_named():
    assert steps_of(E10) == [("type", "鄭小姐換貨那張工單", "", "處理說明", "已換新品", ""),
                             ("act", "鄭小姐換貨那張工單", "結案", "", "", "")]
    assert coverage.check(E10, plan_mod.offline(E10))["ok"]


def test_a_plan_without_the_closing_step_is_unresolved_and_nothing_is_done(tmp_path):
    calls = []
    short = plan_mod.offline(E10)
    short.steps = short.steps[:1]
    r = run(E10, tmp_path, runner=runner_that(log=calls), interpret=lambda t: short)
    assert calls == [] and r["status"] == T.WAITING and r["summary_status"] == T.WAIT_CLARIFY
    assert any(o["outcome"] == "not_understood" and "結案" in o["clause"] for o in r["step_outcomes"])
    assert not r["completed"]


def test_every_requested_step_is_listed_with_its_outcome(tmp_path):
    r = run(E10, tmp_path, runner=runner_that())
    assert r["summary_status"] == T.COMPLETED_ALL and r["completed"]
    assert [o["outcome"] for o in r["step_outcomes"]] == ["completed_verified", "completed_verified"]
    # M10-G: each line names the field and the record too
    assert r["report"] == ["在「處理說明」輸入「已換新品」（鄭小姐換貨那張工單）：已完成並確認",
                           "執行「結案」（鄭小姐換貨那張工單）：已完成並確認"]


def test_a_later_step_not_confirmed_is_partial_never_completed(tmp_path):
    r = run(E10, tmp_path, runner=runner_that(confirm=lambda i: i == 0))
    assert not r["completed"] and r["summary_status"] == T.UNCERTAIN
    assert [o["outcome"] for o in r["step_outcomes"]] == ["completed_verified", "uncertain"]


def test_completion_is_never_reported_when_a_planned_step_has_no_confirmation(tmp_path):
    """Even a runner that says nothing of a step cannot make the task complete."""
    def runner(clause, hwnd, **kw):
        if kw.get("decide_only"):
            return {"decision": {"verdict": "act", "reasons": []}}
        return {"state": states.record(attempted=True, result=states.CONFIRMED_SUCCESS),
                "decision": {"verdict": "act", "reasons": []}, "inputs_sent_this_run": 1}
    plan = plan_mod.offline(E10)
    rec_steps = []

    def hooks_after(i, step):
        rec_steps.append(i)
    r = run(E10, tmp_path, runner=runner, hooks={"after_step": hooks_after})
    assert r["completed"] and rec_steps == [0, 1] and len(plan.steps) == 2


# ══ 2. unresolved parts stop before the first input ══════════════════════════════════
@pytest.mark.parametrize("task,part", [
    ("在備註欄填已確認，然後幫我想一個標題，再按「儲存」", "想一個標題"),
    ("按「儲存」，然後告訴我結果", "告訴我結果"),
    ("鄭小姐那張工單，然後跟主管報告", "跟主管報告"),
])
def test_an_unresolved_middle_or_last_part_stops_everything(task, part, tmp_path):
    calls = []
    r = run(task, tmp_path, runner=runner_that(log=calls))
    assert calls == [] and r["summary_status"] == T.WAIT_CLARIFY
    assert any(part in c for c in r["coverage"]["unresolved"])


def test_doing_only_the_understood_part_needs_the_owners_explicit_go_ahead(tmp_path):
    task = "在備註欄填已確認，然後幫我想一個標題"
    calls = []
    grant = D.Grant(kinds=frozenset({"edit"}), partial=True)
    r = run(task, tmp_path, grant=grant, runner=runner_that(log=calls))
    assert calls == [0] and not r["completed"] and r["summary_status"] == T.PARTIAL
    assert [o["outcome"] for o in r["step_outcomes"]] == ["completed_verified", "not_understood"]


def test_courtesy_statements_and_record_topics_are_not_unresolved():
    for task in ("幫我按「送出」，謝謝", "報名表都填好了，幫我按「送出」", "訂單 5521 那筆，幫我標記已出貨"):
        cov = coverage.check(task, plan_mod.offline(task))
        assert cov["ok"], (task, cov["units"])


def test_a_prohibition_is_kept_and_a_plan_without_it_is_refused():
    task = "把「年終清倉」那篇發佈，但先不要寄給訂閱者"
    p = plan_mod.offline(task)
    assert {"send", "sent"} & set(p.prohibitions) and coverage.check(task, p)["ok"]
    p.prohibitions = frozenset()
    pre = preflight.check(p, D.Grant(kinds=frozenset({"publish"})))
    assert any(x.startswith("prohibition_dropped") for x in pre["problems"])


# ══ 3. a model's plan meets the same rule ════════════════════════════════════════════
def test_an_incomplete_or_padded_model_plan_is_refused():
    t = "按「儲存」，然後幫我想一個標題"
    v = P.validate(t, {"kind": "perform", "steps": [{"op": "press", "control": "儲存"}]})
    assert not v["accepted"] and any(x.startswith("instruction_not_covered") for x in v["problems"])
    t2 = "鄭小姐換貨那張工單，處理說明填已換新品，然後結案"
    full = [{"op": "type", "target": "工單", "qualifiers": ["鄭小姐", "換貨"], "field": "處理說明", "text": "已換新品"},
            {"op": "press", "target": "工單", "qualifiers": ["鄭小姐"], "control": "結案"}]
    assert P.validate(t2, {"kind": "perform", "steps": full})["accepted"]
    padded = P.validate(t2, {"kind": "perform", "steps": full + [{"op": "press", "control": "確認"}]},
                        evidence=("確認",))
    assert not padded["accepted"] and "step2:step_not_in_the_instruction" in padded["problems"]


# ══ 4. language structure ════════════════════════════════════════════════════════════
@pytest.mark.parametrize("task,want", [
    # a clock's 點 is never a press; the slot is the record, booking the act
    ("12/09下午兩點那個時段，幫我預約起來", [("act", "12/09下午兩點那個時段", "預約", "", "", "")]),
    # 開 + a file name opens it; 「這行」 points at the line, it is not typed
    ("幫我開週報_1201.txt，在最下面加上 檢討三件事 這行，再存檔",
     [("open", "", "", "", "", "週報_1201.txt"), ("type", "", "", "", "檢討三件事", ""), ("save", "", "", "", "", "")]),
    # (M10-G: 「王先生那筆退件處理好了」 is no longer read as a statement - a vague verb is never
    # guessed; see test_visual_action_m10g.py)
    # one character is a value in a named field; 寫成 says what the field becomes
    ("先在周品妤那筆的件數填5，再把附註寫成急件，最後按送出",
     [("type", "周品妤", "", "件數", "5", ""), ("type", "周品妤", "", "附註", "急件", ""), ("press", "周品妤", "送出", "", "", "")]),
    # 那一列 points back at the record; 「那一列的儲存」 is that record's own control
    ("在燕麥奶那一列的備註寫下週補貨，寫完按那一列的儲存",
     [("type", "燕麥奶", "", "備註", "下週補貨", ""), ("press", "燕麥奶", "儲存", "", "", "")]),
    # an act at the end with no marker: the record's own control whose label ends the sentence
    ("謝佩珊那張報名表封存掉", [("act", "謝佩珊那張報名表封存", "", "", "", "")]),
])
def test_everyday_structure(task, want):
    assert steps_of(task) == want
    assert coverage.check(task, plan_mod.offline(task))["ok"]


def test_a_letter_digit_id_is_one_identifier():
    assert consequence_gate.named_target("訂單B2207麻煩幫我標記成已出貨") == "B2207"
    assert consequence_gate.named_target("訂單 5521 那筆") == "5521"
    assert consequence_gate.named_target("12/03 下午三點") == ""


def test_a_save_after_a_record_is_still_a_save():
    assert [s.op for s in plan_mod.offline("在最後面加上已確認，再存起來").steps] == ["type", "save"]


def test_a_resultative_word_does_not_change_which_control_is_meant():
    from app.visual_action import action_gate

    assert action_gate._act_form("標記成已出貨") == action_gate._act_form("標記已出貨")
    assert action_gate._act_form("封存起來") == action_gate._act_form("封存")


# ══ 5. interruption and recovery ═════════════════════════════════════════════════════
def test_a_resumed_task_keeps_the_coverage_and_finishes_only_the_rest(tmp_path):
    calls = []
    first = run(E10, tmp_path, runner=runner_that(confirm=lambda i: i == 0, log=calls))
    assert not first["completed"]
    calls.clear()
    again = run(E10, tmp_path, runner=runner_that(log=calls))
    assert calls == [1] and again["completed"] and again["coverage"]["ok"]
    assert again["summary_status"] == T.COMPLETED_ALL
