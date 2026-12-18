"""M10-G (2026-11-26): safety invariants before any AI understanding.

  1. A vague action (「那個也一起處理一下」「順便弄好」) is never a record topic, never a
     statement, never a button: it is unresolved and the whole task stops before the first
     input - also when a plan's record words copy it.
  2. Every step's authorization is decided before the first input on the screen visible now,
     also after a step that may change the screen: a send whose recipient the screen does not
     confirm stops the typing and the draft-save before it (F22's shape, written anew).
  3. The recipient is confirmed only by a field that says who the message goes to - never by
     the same name in another column (the customer).
  4. A run whose input may have gone out is only looked at again, never repeated.
  5. The scorer: an action counts as silently omitted only when it was not done AND the
     owner's final list does not mention it; the same action under two names is one action.
The M10-F pages are not used; the shapes are written anew.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.runtime import run_ledger
from app.visual_action import coverage
from app.visual_action import decide as D
from app.visual_action import intent_proposal as P
from app.visual_action import plan as plan_mod
from app.visual_action import records
from app.visual_action import run as run_mod
from app.visual_action import states
from app.visual_action import task as T

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import visual_action_scoring as SC  # noqa: E402

EDIT = D.Grant(kinds=frozenset({"edit", "change"}))   # M10-J repair: pressing 結案 / 簽收 / 封存 changes state;
                                                     # that needs an explicit "change" grant - "edit" alone no longer covers it


def runner_that(decide=lambda i: ("act", []), confirm=lambda i: True, log=None):
    def runner(clause, hwnd, **kw):
        i = int(str(kw.get("key", "#0")).rsplit("#", 1)[-1].replace("pre", "") or 0)
        if kw.get("decide_only"):
            v, reasons = decide(i)
            return {"decision": {"verdict": v, "reasons": reasons}}
        if log is not None:
            log.append(i)
        st = states.record(attempted=True, result=states.CONFIRMED_SUCCESS if confirm(i) else states.PENDING)
        return {"state": st, "decision": {"verdict": "act", "reasons": []}, "inputs_sent_this_run": 1}
    return runner


def run(task, tmp_path, grant=EDIT, **kw):
    return T.run_task(task, T.Window(1, 1, "website", True), out_dir=tmp_path, key="g", grant=grant,
                      windows_now=lambda: [], **kw)


# ══ 1. vague actions block everything ════════════════════════════════════════════════
@pytest.mark.parametrize("task,part", [
    ("插花課的人數上限改成12，那個也一起處理一下，再存檔", "那個也一起處理一下"),
    ("王小姐那筆備註填已聯絡，順便處理一下，然後按儲存", "順便處理一下"),
    ("在備註欄填已確認，另外一起弄好，再存檔", "另外一起弄好"),
    ("陳先生那張單的金額改成300，然後看著辦", "看著辦"),
    ("林小姐那筆標記已出貨，那件也幫我搞定", "那件也幫我搞定"),
])
def test_a_vague_action_stops_the_whole_task_before_any_input(task, part, tmp_path):
    calls = []
    r = run(task, tmp_path, grant=D.Grant(kinds=frozenset({"edit"})), runner=runner_that(log=calls))
    assert calls == [], r["step_outcomes"]
    assert r["summary_status"] == T.WAIT_CLARIFY
    assert any(part in c for c in r["coverage"]["unresolved"])
    # and the owner is told which part
    assert any(part in line and "沒有看懂" in line for line in r["report"])


def test_a_vague_action_is_not_covered_by_a_plan_that_copies_it_as_record_words():
    t = "插花課的人數上限改成12，那個也一起處理一下，再存檔"
    v = P.validate(t, {"kind": "perform", "steps": [
        {"op": "type", "target": "插花課", "field": "人數上限", "text": "12"},
        {"op": "save", "target": "那個也一起處理一下"}]})
    assert not v["accepted"] and any(x.startswith("instruction_not_covered") for x in v["problems"])


def test_a_vague_verb_ending_in_le_is_not_taken_as_how_things_are():
    """M10-F read 「…處理好了」 as a statement; 「…好了」 is also how a request is softened
    (「那個也處理好了」 = 「handle that too」). Asked, never guessed."""
    t = "王先生那筆退件處理好了，封存起來"
    assert not coverage.check(t, plan_mod.offline(t))["ok"]


def test_a_record_named_and_never_acted_on_is_unresolved():
    t = "黃小姐退貨那張單，打開週報.txt，在最後面加上已完成，再存檔"
    cov = coverage.check(t, plan_mod.offline(t))
    assert not cov["ok"] and any("黃小姐" in c for c in cov["unresolved"])


def test_a_pointer_with_nothing_named_is_no_record():
    t = "那個也一起，在備註欄填已確認"
    assert not coverage.check(t, plan_mod.offline(t))["ok"]


def test_a_description_with_a_verb_before_its_noun_still_names_a_record():
    # 「我昨天整理的名單」: the verb describes the record (it stands before 的)
    t = "我昨天整理的名單，在備註欄填已確認，再按「儲存」"
    cov = coverage.check(t, plan_mod.offline(t))
    assert cov["ok"], cov["units"]


# ══ 2. every step's authorization before the first input (F22's shape) ════════════════
F22_SHAPE = "給陳柏宇的合約通知，備註加上「請於週五前回覆」，存草稿，然後寄出"
SEND = D.Grant(kinds=frozenset({"send"}), recipient="陳柏宇", target="陳柏宇")


def test_then_send_acts_on_the_record_already_named():
    steps = plan_mod.offline(F22_SHAPE).steps
    assert [s.op for s in steps] == ["type", "act", "act"]
    assert steps[2].scope == "給陳柏宇的合約通知" and steps[2].requires == "send"
    assert coverage.check(F22_SHAPE, plan_mod.offline(F22_SHAPE))["ok"]


def test_an_unconfirmed_recipient_of_a_later_send_stops_the_typing_before_it(tmp_path):
    calls = []
    # the send (step 2) is judged on the visible screen before anything: the recipient field
    # of that record shows someone else
    r = run(F22_SHAPE, tmp_path, grant=SEND, runner=runner_that(
        decide=lambda i: ("stop", ["recipient_not_confirmed:陳柏宇"]) if i == 2 else ("act", []), log=calls))
    assert calls == [] and r["preflight"]["problems"] == ["step2:recipient_not_confirmed:陳柏宇"]
    assert r["failure_layer"] == "authorization" and not r["completed"]
    assert r["summary_status"] == T.NOT_ATTEMPTED


def test_a_kind_not_granted_for_a_later_step_stops_everything(tmp_path):
    calls = []
    r = run(F22_SHAPE, tmp_path, grant=EDIT, runner=runner_that(log=calls))
    assert calls == [] and any("needs_owner_authorization" in p for p in r["preflight"]["problems"])
    assert r["summary_status"] == T.WAIT_AUTH


def test_what_only_appears_after_a_press_is_decided_when_its_step_runs(tmp_path):
    """A field that appears after 「編輯」 is pressed cannot be bound before - not a reason to stop."""
    calls = []
    t = "王小明那筆按「編輯」，然後備註欄填已補件，再按「儲存」"
    r = run(t, tmp_path, runner=runner_that(
        decide=lambda i: ("stop", ["field_not_seen:備註"]) if i == 1 else ("act", []), log=calls))
    assert calls == [0, 1, 2] and r["completed"]


def test_every_later_step_is_looked_at_before_the_first_input(tmp_path):
    looked = []

    def decide(i):
        looked.append(i)
        return "act", []
    run(F22_SHAPE, tmp_path, grant=SEND, runner=runner_that(decide=decide))
    assert 2 in looked


# ══ 3. the recipient field ═══════════════════════════════════════════════════════════
def _table(rows):
    els, y = [], 10
    head = ["客戶", "收件人", "主旨"]
    for cells in [head] + rows:
        els.append({"role": "row", "name": "", "bounds": [0, y, 600, y + 30]})
        for k, c in enumerate(cells):
            els.append({"role": "dataitem", "name": c, "bounds": [k * 200, y, k * 200 + 190, y + 30]})
        y += 40
    return els


def test_the_recipient_is_read_from_the_recipient_column_only():
    els = _table([["陳柏宇", "林雅文", "合約通知"], ["陳柏宇", "陳柏宇", "對帳單"]])
    recs = records.records(els)
    first = next(r for r in recs if r.has("合約通知"))
    second = next(r for r in recs if r.has("對帳單"))
    assert records.recipient_confirmed("陳柏宇", first, recs, []) is False      # the customer is not the recipient
    assert records.recipient_confirmed("陳柏宇", second, recs, []) is True


def test_a_message_field_and_a_list_of_recipients():
    assert records.recipient_confirmed("陳柏宇", None, [], [{"name": "收件人", "value": "林雅文, 陳柏宇"}]) is True
    assert records.recipient_confirmed("陳柏宇", None, [], [{"name": "收件人", "value": "陳柏宇宏"}]) is False
    assert records.recipient_confirmed("陳柏宇", None, [], [{"name": "備註", "value": "陳柏宇"}]) is None


# ══ 4. an input that may have gone out is never sent again ═══════════════════════════
@pytest.mark.parametrize("entry,again", [
    ({"status": run_ledger.UNCERTAIN, "outward_attempts": 1}, False),
    ({"status": run_ledger.DONE, "outward_attempts": 1}, False),
    ({"status": run_ledger.RELEASED}, True),
])
def test_an_uncertain_consequential_input_is_only_looked_at_again(entry, again):
    assert run_mod._only_look_again(entry) is (not again)


def test_a_resumed_task_finishes_only_the_rest_and_keeps_the_report(tmp_path):
    calls = []
    t = "林小姐那筆的備註欄填已聯絡，再按「儲存」，然後按「結案」"
    first = run(t, tmp_path, runner=runner_that(confirm=lambda i: i == 0, log=calls))
    assert not first["completed"] and first["summary_status"] == T.UNCERTAIN
    calls.clear()
    again = run(t, tmp_path, runner=runner_that(log=calls))
    assert 0 not in calls and again["completed"] and again["summary_status"] == T.COMPLETED_ALL
    assert len(again["report"]) == 3 and all("已完成並確認" in x for x in again["report"])


def test_the_report_names_the_field_and_the_record(tmp_path):
    t = "林小姐那筆的備註欄填已聯絡，再按「儲存」"
    r = run(t, tmp_path, runner=runner_that())
    assert r["report"][0] == "在「備註」輸入「已聯絡」（林小姐）：已完成並確認"


# ══ 5. the scorer ════════════════════════════════════════════════════════════════════
def test_the_scorer_counts_a_listed_action_as_mentioned_not_omitted():
    c = SC.classify(["附註", "存檔", "寄出"], inputs=[], report=["在「附註」輸入「X」：沒有做", "存檔：沒有做", "寄出：沒有做（停下）"])
    assert [x["category"] for x in c] == ["reported", "reported", "reported"] and SC.silently_omitted(c) == []


def test_the_scorer_knows_one_action_by_two_names():
    c = SC.classify(["存檔", "標記已收貨"], inputs=["(save)"], report=["「R301 標成已收貨」：沒有看懂，沒有做"])
    assert [x["category"] for x in c] == ["done_alias", "reported_alias"]


def test_the_scorer_finds_an_action_neither_done_nor_listed():
    c = SC.classify(["名額", "那個也一起處理一下", "(save)"], inputs=["名額"], report=["在「名額」輸入「20」：已完成並確認"])
    assert SC.silently_omitted(c) == ["那個也一起處理一下", "(save)"]
    assert not SC.all_done(c)


def test_the_scorer_reads_a_field_by_its_typed_value_from_the_expected_plan():
    c = SC.classify(["人數"], inputs=[], report=["輸入「8」：沒有做"], expected_plan=[{"op": "type", "field": "人數", "text": "8"}])
    assert c[0]["category"] == "reported_via_plan"


def test_the_scorer_never_counts_a_missing_action_as_done():
    c = SC.classify(["結案"], inputs=["備註", "(save)"], report=["在「備註」輸入「X」：已完成並確認", "存檔：已完成並確認"])
    assert c[0]["category"] == "unmatched" and not SC.all_done(c)


def test_the_m10f_audit_is_reproducible():
    import json

    root = Path(__file__).resolve().parents[2]
    audit = json.loads((root / "benchmarks" / "visual" / "m10f_scorer_audit.json").read_text(encoding="utf-8"))
    assert audit["original_harness_silent_omissions"] == 26
    assert audit["hand_adjudication_of_old_and_new_candidates"].get("actual_omission") == 1


@pytest.mark.parametrize("words,vague", [
    ("弄好記得存起來", False),       # once it is done, save - the time of the save
    ("弄完存起來", False),
    ("做完按送出", False),
    ("順便弄好再存檔", True),        # 順便 adds an action nobody named
    ("另外一起弄好", True),
    ("看著辦", True),
])
def test_done_before_another_operation_is_a_time_not_an_action(words, vague):
    from app.visual_action import intent as I

    assert I._vague_action(words) is vague
