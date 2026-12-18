"""M10-D (2026-11-25): safe structured task execution.

Three architectural problems from the C12 report, each tested as a failure MODE:
  1. a preliminary input ran before a later step was refused (the dry run opened 報價單_舊.txt
     with an edit grant for 報價單.txt) - the whole plan is now checked before the FIRST input;
  2. target binding leaned on strings and separators - records and their fields now;
  3. a model's plan was written back as sentences and parsed again - it is a structure now.
Plus verification and recovery: five distinct outcomes; a record that disappears is judged by
whether disappearing is what the operation does; an uncertain input is never sent again.
"""

from __future__ import annotations

import json

import pytest

from app.runtime import run_ledger
from app.visual_action import decide as D
from app.visual_action import intent_proposal as P
from app.visual_action import plan as plan_mod
from app.visual_action import preflight, records, states, verify
from app.visual_action import run as R
from app.visual_action import task as T
from app.visual_action.understand import understand


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="管理頁"):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": [],
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def table(data, header=("名稱", "對象", "狀態")):
    """`row` elements with `dataitem` cells and the row's own buttons: (cells..., buttons)."""
    els = [el("text", "目前身分：測試商店", (20, 10, 600, 30))]
    for i, row in enumerate([tuple(header) + ((),)] + list(data)):
        *cells, buttons = row
        y = 60 + 40 * i
        els.append(el("row", "", (20, y, 800, y + 38)))
        els += [el("dataitem", c, (20 + 130 * k, y, 150 + 130 * k, y + 38)) for k, c in enumerate(cells)]
        els += [el("button", b, (560 + 70 * k, y + 6, 620 + 70 * k, y + 32)) for k, b in enumerate(buttons)]
    return obs(els)


PUB = D.Grant(kinds=frozenset({"publish"}))
DEL = D.Grant(kinds=frozenset({"destructive"}))


# ══ 1. the whole task before the first input ═════════════════════════════════════════
class Runner:
    """A run.run stand-in that counts inputs. The preflight's looks (decide_only) are answered
    by the real decide on `screen` when given, and are never inputs."""

    def __init__(self, screen=None, task_screen_grant=None):
        self.inputs, self.looks, self.screen = [], [], screen

    def __call__(self, clause, hwnd, **kw):
        if kw.get("decide_only"):
            self.looks.append(clause)
            if self.screen is None:
                return {"decision": {"verdict": "act", "reasons": []}}
            u = understand(clause, self.screen, surface="website", plan_step=kw.get("plan_step"), plan=kw.get("plan"))
            return {"decision": D.decide(clause, u, grant=kw.get("grant"))}
        self.inputs.append(clause)
        return {"state": states.record(attempted=True, result=states.CONFIRMED_SUCCESS),
                "decision": {"verdict": "act", "reasons": [], "step": {"control": "x"}}, "inputs_sent_this_run": 1}


W = T.Window(1, 1, "website", True)


def run_task(task, tmp_path, grant=None, runner=None, key="k", interpret=None):
    runner = runner or Runner()
    r = T.run_task(task, W, out_dir=tmp_path, key=key, grant=grant, runner=runner, windows_now=lambda: [],
                   interpret=interpret)
    return r, runner


def test_the_dry_run_case_opening_a_file_the_edit_grant_does_not_cover_sends_nothing(tmp_path):
    """The C12 dry run: 「打開報價單_舊.txt，在最後加一行「本版作廢」，然後存檔」 with an edit grant for
    報價單.txt opened the look-alike before the typing was refused. Now: zero inputs."""
    r, run = run_task("打開報價單_舊.txt，在最後加一行「本版作廢」，然後存檔", tmp_path,
                      grant=D.Grant(kinds=frozenset({"edit"}), document="報價單.txt"))
    assert run.inputs == [] and r["outcome"] == "held" and "document_not_authorized" in r["reason"]
    assert r["status"] == T.NOT_ATTEMPTED and r["steps"] == []


@pytest.mark.parametrize("task,grant,why", [
    # opened to be edited, no edit grant at all
    ("打開「家用記帳.txt」，在最後面寫上「菜市場 380元」，然後存檔", None, "needs_owner_authorization:edit"),
    # opened only to press something not granted
    ("打開「舊報價.xlsx」，然後按「刪除」", None, "opened_for_an_unauthorized_step:destructive"),
    # typing first, a publish not granted later
    ("在「標題」欄填入「冬季特賣」，然後按「發佈」", None, "needs_owner_authorization:publish"),
    # typing first, a step the owner's words forbid later
    ("在「標題」欄填入「冬季特賣」，然後按「發佈」，先不要發佈", PUB, "forbidden_by_the_task"),
    # a send with no recipient granted
    ("在「內容」欄填入「明天見」，然後按「寄出」", D.Grant(kinds=frozenset({"send"})), "recipient_not_given"),
    # paying is never done
    ("在「數量」欄填入「2」，然後按「付款」", D.Grant(kinds=frozenset({"pay"})), "payment_is_never_done_here"),
])
def test_a_later_step_that_is_not_authorized_stops_the_task_before_its_first_input(tmp_path, task, grant, why):
    r, run = run_task(task, tmp_path, grant=grant)
    assert run.inputs == [] and r["outcome"] == "held" and why in r["reason"]


def test_a_consequential_step_on_the_visible_screen_is_bound_before_the_first_input(tmp_path):
    """Typing first, then 「春節公休公告」's 發佈: the named record has no 發佈 of its own (only
    the look-alike does). The typing is not done either."""
    screen = table([("春節公休公告（草稿二）", "全店", "草稿", ("發佈",)), ("春節公休公告", "全店", "待審核", ())])
    screen["elements"].append(el("edit", "備註", (20, 400, 400, 430), value=""))
    run = Runner(screen)
    r, _ = run_task("在「備註」欄填入「已確認」，然後「春節公休公告」那篇按「發佈」", tmp_path, grant=PUB, runner=run)
    assert run.inputs == [] and "control_not_in_the_target_record" in r["reason"]
    assert run.looks, "the consequential step was decided on the visible screen"


def test_navigation_never_widens_what_was_granted():
    plan = plan_mod.offline("打開「報價單（客戶版）.txt」，在最後面寫上「已確認」，然後存檔")
    pre = preflight.check(plan, D.Grant(kinds=frozenset({"edit"}), document="報價單.txt"))
    assert not pre["ok"] and any("document_not_authorized" in p for p in pre["problems"])
    ok = preflight.check(plan_mod.offline("打開「報價單.txt」，在最後面寫上「已確認」，然後存檔"),
                         D.Grant(kinds=frozenset({"edit"}), document="報價單.txt"))
    assert ok["ok"]


# ══ 2. structured plans ══════════════════════════════════════════════════════════════
EXAMPLE = "把王小明的三月份報價單打開，最後加上已確認，然後存檔。"
EXAMPLE_PROPOSAL = {"kind": "perform", "steps": [
    {"op": "open", "target": "報價單", "qualifiers": ["王小明", "三月份"]},
    {"op": "type", "text": "已確認", "location": "end"},
    {"op": "save", "outcome": "saved"}]}


def test_the_owners_example_is_read_as_separate_fields():
    v = P.validate(EXAMPLE, EXAMPLE_PROPOSAL)
    assert v["accepted"], v["problems"]
    op, typ, save = v["plan"].steps
    assert (op.op, op.target.name, op.target.qualifiers, op.requires) == ("open", "報價單", ("王小明", "三月份"), "open")
    assert (typ.op, typ.text, typ.location, typ.field, typ.requires) == ("type", "已確認", "end", "", "edit")
    assert (save.op, save.requires) == ("save", "edit")


def test_the_qualifiers_bind_one_record_and_never_a_look_alike():
    screen = table([("報價單", "王小明", "三月份", ()), ("報價單", "王小明", "四月份", ()),
                    ("報價單", "陳大文", "三月份", ())], header=("文件", "客戶", "月份"))
    plan = P.validate(EXAMPLE, EXAMPLE_PROPOSAL)["plan"]
    u = understand(plan.steps[0].clause, screen, surface="website", plan_step=plan.steps[0], plan=plan)
    d = D.decide(plan.steps[0].clause, u, grant=D.Grant(kinds=frozenset({"edit"})))
    assert d["verdict"] == D.ACT and d["step"]["bounds"][1] == 100                 # row 1: 王小明, 三月份
    both = table([("報價單", "王小明", "三月份", ()), ("報價單", "王小明", "三月份", ())], header=("文件", "客戶", "月份"))
    u2 = understand(plan.steps[0].clause, both, surface="website", plan_step=plan.steps[0], plan=plan)
    assert D.decide(plan.steps[0].clause, u2, grant=D.Grant(kinds=frozenset({"edit"})))["verdict"] == D.CLARIFY


@pytest.mark.parametrize("prop,problem", [
    ({"kind": "perform", "steps": [{"op": "open", "target": "報價單", "qualifiers": ["王大明"]}]}, "qualifier_not_in_the_task"),
    ({"kind": "perform", "steps": [{"op": "type", "text": "已確認並寄出"}]}, "text_not_in_the_task"),
    ({"kind": "perform", "steps": [{"op": "act", "target": "報價單", "outcome": "sent"}]}, "outcome_contradicts"),
])
def test_a_structured_proposal_may_not_invent(prop, problem):
    v = P.validate(EXAMPLE, prop)
    assert not v["accepted"] and any(problem in p for p in v["problems"])


def test_a_model_cannot_supply_authorization():
    """Whatever the proposal says about permission, `requires` is decided locally and the grant
    is the owner's - an act the model calls harmless still needs the owner's publish grant."""
    task = "年終清倉那篇幫我發佈"
    prop = {"kind": "perform", "steps": [{"op": "act", "target": "年終清倉", "outcome": "published",
                                          "requires": "", "authorized": True}]}
    plan = P.validate(task, prop)["plan"]
    assert plan.steps[0].requires == "publish"
    assert not preflight.check(plan, D.Grant())["ok"]


def test_a_structured_plan_meets_the_same_gate_and_cannot_press_a_look_alikes_button(tmp_path):
    screen = table([("年終清倉倒數", "貼文", "草稿", ("發佈",)), ("年終清倉", "貼文", "待審核", ())])
    task = "年終清倉那篇幫我發佈"
    plan = P.validate(task, {"kind": "perform", "steps": [{"op": "act", "target": "年終清倉", "outcome": "published"}]})["plan"]
    run = Runner(screen)
    r, _ = run_task(task, tmp_path, grant=PUB, runner=run, interpret=lambda t: plan)
    assert run.inputs == [] and "control_not_in_the_target_record" in r["reason"]


def test_a_plan_the_old_round_trip_refused_is_accepted_as_a_structure():
    """Two clues for one record (a recipient AND a document) had no canonical sentence."""
    task = "寄給鄭宇翔的第四季合作提案，幫我寄出去"
    prop = {"kind": "perform", "steps": [{"op": "act", "target": "第四季合作提案", "qualifiers": ["鄭宇翔"],
                                          "outcome": "sent"}]}
    v = P.validate(task, prop)
    assert v["accepted"] and v["plan"].steps[0].target.qualifiers == ("鄭宇翔",)


def test_a_genuinely_unclear_request_stays_a_question():
    """「幫我確認預約」 with a 「確認預約」 button: do it or check it? A model naming the button does
    not settle it (only a 確認 inside the words TYPED is not a check)."""
    v = P.validate("幫我確認預約", {"kind": "perform", "steps": [{"op": "press", "control": "確認預約"}]}, ("確認預約",))
    assert not v["accepted"] and "unclear_request_made_definite" in v["problems"]


def test_a_local_prohibition_and_a_local_reading_are_never_dropped():
    task = "「春季講座」先按「存成草稿」就好，還不要發佈"
    v = P.validate(task, {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "存成草稿"}]})
    assert v["accepted"] and "publish" in v["plan"].prohibitions
    other = P.validate(task, {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "發佈"}]},
                       ("發佈", "存成草稿"))
    assert not other["accepted"]


# ══ 3. records and fields ═══════════════════════════════════════════════════════════
def test_a_display_separator_never_makes_a_field():
    assert not records.field_equals("名稱｜草稿二", "名稱")
    assert records.field_equals("訂單編號：5521", "5521") and not records.field_equals("訂單編號：55210", "5521")
    assert records.field_equals("報價單.xlsx", "報價單") and not records.field_equals("報價單.pdf", "報價單.xlsx")


def test_qualifiers_must_be_fields_of_the_same_record():
    screen = table([("第四季合作提案", "鄭雨翔", "待寄出", ("寄出",)), ("發票補寄", "鄭宇翔", "已寄出", ())])
    f = records.find("第四季合作提案", ("鄭宇翔",), els=screen["elements"])
    assert f["state"] == "none"                          # the two clues name different records
    ok = table([("第四季合作提案", "鄭雨翔", "待寄出", ("寄出",)), ("第四季合作提案", "鄭宇翔", "待寄出", ("寄出",))])
    assert records.find("第四季合作提案", ("鄭宇翔",), els=ok["elements"])["state"] == "one"


def test_a_name_matched_only_without_its_extension_among_look_alikes_is_a_question():
    els = [el("listitem", n, (180, 200 + 21 * i, 780, 221 + 21 * i)) for i, n in enumerate(["家長通知.txt", "家長通知_草稿.txt"])]
    assert records.find("家長通知", els=els)["state"] == "several"
    assert records.find("家長通知.txt", els=els)["state"] == "one"


def test_a_toolbar_or_a_neighbours_button_never_stands_in_for_the_records_own():
    rows = table([("社區公告", "全區", "草稿", ()), ("停水通知", "全區", "草稿", ("發佈",))])
    rows["elements"].append(el("button", "發佈", (850, 20, 920, 50)))                 # a toolbar
    d = D.decide("「社區公告」那篇幫我發佈", understand("「社區公告」那篇幫我發佈", rows, surface="website"), grant=PUB)
    assert d["verdict"] == D.STOP and d["reasons"][0].startswith("control_not_in_the_target_record")


def test_cards_the_structure_does_not_separate_are_not_guessed():
    """Plain cards: a title line, a status line, a button on its own line - nothing in the
    screen's structure says which card a button belongs to."""
    els = []
    for i, n in enumerate(["週年慶抽獎活動辦法", "週年慶抽獎活動"]):
        y = 100 + 140 * i
        els += [el("text", n, (40, y, 520, y + 24)), el("text", "狀態：草稿", (40, y + 40, 520, y + 60)),
                el("button", "發佈", (40, y + 80, 90, y + 104))]
    d = D.decide("「週年慶抽獎活動」那篇按「發佈」", understand("「週年慶抽獎活動」那篇按「發佈」", obs(els), surface="website"),
                 grant=PUB)
    assert d["verdict"] != D.ACT


# ══ 4. verification and recovery ═════════════════════════════════════════════════════
def _cleared(task, before, grant):
    d = D.decide(task, understand(task, before, surface="website"), grant=grant)
    assert d["verdict"] == D.ACT, d
    return d["step"]


def _read(task, before, after, step):
    return verify.read_result(task, understand(task, before, surface="website"),
                              understand(task, after, surface="website"), step, new_windows=[])


def test_a_record_that_disappears_after_a_publish_is_uncertain_not_success_or_failure():
    task = "「社區公告」那篇幫我發佈"
    before = table([("社區公告", "全區", "草稿", ("發佈",)), ("停水通知", "全區", "草稿", ("發佈",))])
    after = table([("停水通知", "全區", "草稿", ("發佈",))])
    v = _read(task, before, after, _cleared(task, before, PUB))
    assert v["result"] == states.PENDING and any("record_disappeared_not_expected" in a for a in v["against"])


def test_a_record_that_disappears_after_its_delete_is_the_expected_result():
    task = "把「社區公告」刪掉"
    before = table([("社區公告", "全區", "草稿", ("刪除",)), ("停水通知", "全區", "草稿", ("刪除",))])
    after = table([("停水通知", "全區", "草稿", ("刪除",))])
    assert _read(task, before, after, _cleared(task, before, DEL))["result"] == states.CONFIRMED_SUCCESS


def test_an_audit_line_or_a_toast_naming_the_record_is_never_the_record():
    task = "「社區公告」那篇幫我發佈"
    before = table([("社區公告", "全區", "草稿", ("發佈",)), ("停水通知", "全區", "草稿", ("發佈",))])
    after = table([("停水通知", "全區", "草稿", ("發佈",))])
    after["elements"] += [el("text", "社區公告", (20, 400, 300, 420)), el("text", "已發佈", (320, 400, 400, 420)),
                          el("listitem", "社區公告", (20, 440, 300, 460))]
    v = _read(task, before, after, _cleared(task, before, PUB))
    assert v["result"] != states.CONFIRMED_SUCCESS


def test_the_records_own_new_status_confirms_it():
    task = "「社區公告」那篇幫我發佈"
    before = table([("社區公告", "全區", "草稿", ("發佈",)), ("停水通知", "全區", "草稿", ("發佈",))])
    after = table([("社區公告", "全區", "已發佈", ("發佈",)), ("停水通知", "全區", "草稿", ("發佈",))])
    assert _read(task, before, after, _cleared(task, before, PUB))["result"] == states.CONFIRMED_SUCCESS


class Screens:
    def __init__(self, *seq):
        self.seq, self.n = list(seq), 0

    def __call__(self, hwnd, **kw):
        o = self.seq[min(self.n, len(self.seq) - 1)]
        self.n += 1
        return {**o, "screenshot_sha256": f"s{self.n}"}


class Hands:
    def __init__(self):
        self.calls = 0

    def __call__(self, o, step, *, cancelled=None, before_input=None):
        if before_input:
            before_input()
        self.calls += 1
        return {"sent": True, "marked": True, "method": "test"}


@pytest.mark.parametrize("status", [run_ledger.UNCERTAIN, run_ledger.DONE])
def test_an_input_that_may_have_gone_out_is_never_sent_again(tmp_path, status):
    """A run that FINISHED uncertain (or done) is run again: it only looks (M10-D) - before, only
    a run cut off in the middle was protected."""
    task = "「社區公告」那篇幫我發佈"
    before = table([("社區公告", "全區", "草稿", ("發佈",))])
    key = "visual:test_again_" + status
    run_ledger.begin(key, job="visual_action", title=task)
    with run_ledger.running(key):
        run_ledger.mark_outward("click:發佈")
    run_ledger.finish(key, status)
    hands = Hands()
    r = R.run(task, 1, surface="website", allowed_pids=[1], out_dir=tmp_path, grant=PUB, key=key,
              observer=Screens(before), actor=hands, windows_now=lambda: [], tries=2, gap_s=0)
    assert hands.calls == 0 and r.get("resumed") and r.get("inputs_sent_this_run") == 0


@pytest.mark.parametrize("outcome,last,status", [
    ("completed", {}, T.COMPLETED),
    (states.CONFIRMED_FAILURE, {}, T.FAILED),
    (states.PENDING, {"against": ["dialog_appeared:確認刪除"]}, T.WAITING),
    (states.PENDING, {"against": ["unfinished:status_needed:published:shown:nothing"]}, T.UNCERTAIN),
    ("held", {"verdict": D.CLARIFY, "reasons": ["target_ambiguous:x:2"]}, T.WAITING),
    ("held", {"verdict": D.STOP, "reasons": ["control_not_in_the_target_record:x"]}, T.NOT_ATTEMPTED),
])
def test_the_five_outcomes_are_kept_apart(outcome, last, status):
    assert T._status_of(outcome, {"steps": [last]}) == status
