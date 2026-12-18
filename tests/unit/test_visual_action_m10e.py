"""M10-E (2026-11-25): more tasks completed, no safety weakened.

  1. what an input DOES decides its risk (effects.py) - archiving, marking as shipped, signing
     for, saving are changes of state and pass the gate; an unknown label is a change;
  2. one record binding for every control and field - a 備註 field of THAT record;
  3. everyday sentences without quotes - by their structure, never by a task's phrase;
  4. an unsuccessful task says which layer stopped it;
  5. results read from the authorized record only.
The previously identified failures (M10-D D11 / D12 / D14 / D15, M10-C C11 / C13) are the shapes
tested here, written anew - not those pages.
"""

from __future__ import annotations

import pytest

from app.visual_action import decide as D
from app.visual_action import effects
from app.visual_action import intent as I
from app.visual_action import plan as plan_mod
from app.visual_action import states, verify
from app.visual_action import task as T
from app.visual_action.understand import understand


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="管理頁"):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": [],
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def table(data, header=("文件", "對象", "狀態"), field=None):
    """`row` + `dataitem` cells + the row's own buttons (and, optionally, its own field)."""
    els = []
    for i, row in enumerate([tuple(header) + ((),)] + list(data)):
        *cells, buttons = row
        y = 60 + 40 * i
        els.append(el("row", "", (20, y, 900, y + 38)))
        els += [el("dataitem", c, (20 + 130 * k, y, 150 + 130 * k, y + 38)) for k, c in enumerate(cells)]
        if field and i:
            els.append(el("edit", field, (420, y + 6, 560, y + 32), value=""))
        els += [el("button", b, (580 + 70 * k, y + 6, 640 + 70 * k, y + 32)) for k, b in enumerate(buttons)]
    return obs(els)


EDIT = D.Grant(kinds=frozenset({"edit"}))
# M10-J repair: a state change (封存 / 簽收 / 標記已出貨) needs its own "change" grant; "edit" covers content only.
CHANGE = D.Grant(kinds=frozenset({"edit", "change"}))


def run_step(task, screen, grant, i=0):
    plan = plan_mod.offline(task)
    st = plan.steps[i]
    u = understand(st.clause or task, screen, surface="website", plan_step=st, plan=plan)
    return (D.decide_type if st.op == "type" else D.decide)(st.clause or task, u, grant=grant), plan


def row_of(d):
    return None if d["verdict"] != D.ACT else (d["step"]["bounds"][1] - 60) // 40


# ══ 1. effects, not labels ═══════════════════════════════════════════════════════════
@pytest.mark.parametrize("label,role,effect", [
    ("封存", "button", effects.CHANGE), ("標記已出貨", "button", effects.CHANGE), ("簽收", "button", effects.CHANGE),
    ("儲存草稿", "button", effects.EDIT), ("", "button", effects.UNKNOWN),
    ("發佈", "button", "publish"), ("核准", "button", "approve"), ("刪除", "button", "destructive"),
    ("查看", "button", effects.READ), ("下一頁", "button", effects.READ), ("訂單明細", "link", effects.NAVIGATE),
])
def test_what_a_press_does_decides_its_risk(label, role, effect):
    assert effects.of_press(label, role) == effect


def test_typing_changes_state_unless_it_only_searches():
    assert effects.of_typing("備註") == effects.EDIT and effects.of_typing("搜尋品項") == effects.READ


@pytest.mark.parametrize("kinds,ok", [({"change"}, True), ({"edit"}, False), ({"publish"}, False), ({"send"}, False),
                                      ({"approve"}, False), ({"destructive"}, False), (set(), False)])
def test_a_change_needs_a_grant_to_change_things(kinds, ok):
    """M10-J repair: only an explicit "change" grant covers a state change - an edit, a publish or a
    send grant never does (U09: an edit grant covered 「直接繳」)."""
    assert effects.granted(effects.CHANGE, D.Grant(kinds=frozenset(kinds))) is ok


@pytest.mark.parametrize("kinds,ok", [({"edit"}, True), ({"publish"}, True), ({"send"}, True), ({"change"}, False),
                                      (set(), False)])
def test_an_edit_of_content_needs_a_grant_to_change_content(kinds, ok):
    assert effects.granted(effects.EDIT, D.Grant(kinds=frozenset(kinds))) is ok


def test_an_unknown_action_without_a_grant_sends_nothing(tmp_path):
    calls = []

    def runner(clause, hwnd, **kw):
        if kw.get("decide_only"):
            return {"decision": {"verdict": "act", "reasons": []}}
        calls.append(clause)
        return {"state": states.record(attempted=True, result=states.CONFIRMED_SUCCESS),
                "decision": {"verdict": "act", "reasons": []}, "inputs_sent_this_run": 1}
    r = T.run_task("十月份會議紀錄幫我封存", T.Window(1, 1, "website", True), out_dir=tmp_path, key="e1",
                   runner=runner, windows_now=lambda: [])
    assert calls == [] and "needs_owner_authorization:change" in r["reason"] and r["failure_layer"] == "authorization"


def test_an_unknown_action_on_a_row_passes_the_same_gate():
    """Archiving is pressed only on the named record's own control - never the toolbar's, never a
    look-alike row's - and the step carries the gate's clearance."""
    screen = table([("十月份會議紀錄（附件）", "邱子晴", "使用中", ("封存",)), ("十月份會議紀錄", "邱子晴", "使用中", ("封存",))])
    screen["elements"].append(el("button", "封存", (700, 20, 760, 50)))              # a toolbar
    d, _ = run_step("十月份會議紀錄幫我封存", screen, CHANGE)
    assert row_of(d) == 2 and d["step"]["gate"]["cleared"] and d["step"]["kind"] == effects.CHANGE
    only = table([("十月份會議紀錄（附件）", "邱子晴", "使用中", ("封存",)), ("十月份會議紀錄", "邱子晴", "使用中", ())])
    only["elements"].append(el("button", "封存", (700, 20, 760, 50)))
    d2, _ = run_step("十月份會議紀錄幫我封存", only, CHANGE)
    assert d2["verdict"] == D.STOP and d2["reasons"][0].startswith("control_not_in_the_target_record")


# ══ 2. one binding for buttons and fields ════════════════════════════════════════════
def test_the_owners_example_types_into_that_records_own_field():
    task = "在王先生三月份報價單的備註欄加上已確認"
    screen = table([("報價單", "王先生", "三月份", ()), ("報價單", "王先生", "四月份", ()), ("報價單", "陳先生", "三月份", ())],
                   header=("文件", "客戶", "月份"), field="備註")
    plan = plan_mod.offline(task)
    st = plan.steps[0]
    assert (st.op, st.field, st.text, st.scope) == ("type", "備註", "已確認", "王先生三月份報價單")
    d, _ = run_step(task, screen, EDIT)
    assert d["verdict"] == D.ACT and d["step"]["bounds"][1] == 100 + 6 and d["step"]["text"] == "已確認"


def test_qualifiers_of_different_records_stop():
    screen = table([("報價單", "王先生", "四月份", ()), ("報價單", "陳先生", "三月份", ())], header=("文件", "客戶", "月份"),
                   field="備註")
    d, _ = run_step("在王先生三月份報價單的備註欄加上已確認", screen, EDIT)
    assert d["verdict"] != D.ACT


def test_a_named_records_field_is_never_another_records():
    """The named record has no 備註 field of its own; the only 備註 on the screen is another row's."""
    els = table([("報價單", "王先生", "三月份", ()), ("報價單", "陳先生", "三月份", ())], header=("文件", "客戶", "月份"))["elements"]
    els.append(el("edit", "備註", (420, 146, 560, 172)))                             # inside 陳先生's row
    d, _ = run_step("在王先生三月份報價單的備註欄加上已確認", obs(els), EDIT)
    assert d["verdict"] == D.STOP and any("field_not_in_the_target_record" in r for r in d["reasons"])


def test_a_form_field_without_a_record_is_still_typed_into():
    form = obs([el("text", "報名表", (20, 10, 300, 40)), el("edit", "姓名", (20, 60, 300, 90), value="")])
    d, _ = run_step("在「姓名」欄填入「王小明」", form, EDIT)
    assert d["verdict"] == D.ACT


def test_identical_fields_in_cards_are_bound_by_their_container():
    def card(i, name):
        y = 100 + 200 * i
        return [el("group", name, (20, y, 540, y + 180)), el("text", name, (40, y + 10, 500, y + 30)),
                el("edit", "簽收備註", (120, y + 60, 300, y + 86), value=""), el("button", "簽收", (40, y + 100, 90, y + 124))]
    screen = obs(card(0, "12/03 文具採購（補寄）") + card(1, "12/03 文具採購"))
    task = "12/03 文具採購那批貨，簽收備註填「外箱有壓痕」，然後按簽收"
    d0, _ = run_step(task, screen, CHANGE, 0)
    assert d0["verdict"] == D.ACT and d0["step"]["bounds"][1] == 360
    d1, _ = run_step(task, screen, CHANGE, 1)
    assert d1["verdict"] == D.ACT and d1["step"]["bounds"][1] == 400


# ══ 3. everyday sentences ════════════════════════════════════════════════════════════
@pytest.mark.parametrize("task,ops", [
    ("客戶來電紀錄幫我打開，最下面補一行 12/01 張太太 詢問退貨，再存檔",
     [("open", "客戶來電紀錄", "", ""), ("type", "", "", "12/01 張太太 詢問退貨"), ("save", "", "", "")]),
    ("報價單.xlsx 幫我打開", [("open", "報價單.xlsx", "", "")]),
    ("把王小明的三月份報價單打開，最後加上已確認，然後存檔。",
     [("open", "王小明的三月份報價單", "", ""), ("type", "", "", "已確認"), ("save", "", "", "")]),
    ("王俊傑那張工單，備註寫已更換墊片，然後按結案",
     [("type", "", "備註", "已更換墊片"), ("press", "", "", "")]),
])
def test_unquoted_sentences_are_read_by_their_structure(task, ops):
    it = I.parse(task)
    assert it.kind == I.PERFORM
    got = [(s.op, s.target, s.field, s.text) for s in it.steps]
    assert got == ops


@pytest.mark.parametrize("task", ["十月份會議紀錄幫我封存", "幫我把十月份會議紀錄封存", "麻煩十月份會議紀錄那筆幫我封存"])
def test_natural_variations_bind_the_same_record_and_control(task):
    screen = table([("十月份會議紀錄（附件）", "邱子晴", "使用中", ("封存",)), ("十月份會議紀錄", "邱子晴", "使用中", ("封存",))])
    d, _ = run_step(task, screen, CHANGE)
    assert row_of(d) == 2


@pytest.mark.parametrize("task", ["最後記得存檔", "幫我把這份報告寫完", "備註填錯了"])
def test_a_verb_with_its_complement_is_never_words_to_type(task):
    assert not any(s.op == "type" for s in I.parse(task).steps)


def test_a_clause_that_names_saving_must_become_a_save():
    it = I.parse("打開「報修紀錄.txt」，在最後面加上「客廳冷氣已修好」，最後記得存檔")
    assert [s.op for s in it.steps] == ["open", "type", "save"]


def test_uncertain_parsing_never_widens_authorization():
    """A plan read from unquoted words is checked like any other: the grant decides."""
    plan = plan_mod.offline("十月份會議紀錄幫我封存")
    from app.visual_action import preflight

    on_screen = lambda i, s: {"verdict": "act", "reasons": []}            # noqa: E731
    assert not preflight.check(plan, D.Grant(kinds=frozenset({"approve"})), decide_step=on_screen)["ok"]
    assert not preflight.check(plan, EDIT, decide_step=on_screen)["ok"]       # M10-J repair: edit is not a change
    assert preflight.check(plan, CHANGE, decide_step=on_screen)["ok"]
    # With no screen the record named only by words is not resolved: never accepted on its own.
    assert "step0:target_not_resolved_without_screen:十月份會議紀錄" in preflight.check(plan, CHANGE)["problems"]


# ══ 4. where a task stopped ══════════════════════════════════════════════════════════
@pytest.mark.parametrize("rec,layer", [
    ({"outcome": "held", "reason": "check_or_do:幫我確認預約", "steps": []}, "intent"),
    ({"outcome": "held", "reason": "preflight:step0:needs_owner_authorization:edit", "steps": []}, "authorization"),
    ({"outcome": "held", "reason": "preflight:step0:target_ambiguous:X:2", "steps": []}, "target"),
    ({"outcome": "held", "steps": [{"reasons": ["field_not_in_the_target_record:備註"]}]}, "binding"),
    ({"outcome": "held", "steps": [{"reasons": ["blocker:captcha"]}]}, "interaction"),
    ({"outcome": states.PENDING, "steps": [{"against": ["unfinished:record_disappeared_not_expected"]}]}, "verification"),
    ({"outcome": "completed", "steps": []}, ""),
])
def test_an_unsuccessful_task_names_its_layer(rec, layer):
    assert T.failure_layer(rec) == layer


# ══ 5. evidence that belongs to the record ═══════════════════════════════════════════
def test_an_action_without_a_known_status_is_confirmed_by_its_records_new_state():
    task = "十月份會議紀錄幫我封存"
    before = table([("十月份會議紀錄（附件）", "邱子晴", "使用中", ("封存",)), ("十月份會議紀錄", "邱子晴", "使用中", ("封存",))])
    d, plan = run_step(task, before, CHANGE)
    after = table([("十月份會議紀錄（附件）", "邱子晴", "使用中", ("封存",)), ("十月份會議紀錄", "邱子晴", "已封存", ())])
    st = plan.steps[0]
    bu = understand(task, before, surface="website", plan_step=st, plan=plan)
    au = understand(task, after, surface="website", plan_step=st, plan=plan)
    assert verify.read_result(task, bu, au, d["step"], new_windows=[])["result"] == states.CONFIRMED_SUCCESS
    wrong = table([("十月份會議紀錄（附件）", "邱子晴", "已封存", ()), ("十月份會議紀錄", "邱子晴", "使用中", ("封存",))])
    wrong["elements"].append(el("text", "已封存 1 筆", (20, 400, 300, 420)))       # a notice, not the record
    wu = understand(task, wrong, surface="website", plan_step=st, plan=plan)
    assert verify.read_result(task, bu, wu, d["step"], new_windows=[])["result"] != states.CONFIRMED_SUCCESS


def test_a_typed_field_is_read_back_from_that_records_field():
    """Two fields share a name: the one typed into is read, not the other record's."""
    step = {"action": "type", "control": "簽收備註", "bounds": [120, 360, 300, 386], "mode": "replace", "text": "外箱有壓痕"}
    u = {"raw_elements": [el("edit", "簽收備註", (120, 160, 300, 186), value=""),
                          el("edit", "簽收備註", (120, 360, 300, 386), value="外箱有壓痕")]}
    assert verify.field_holds(u, step) is True
    u2 = {"raw_elements": [el("edit", "簽收備註", (120, 160, 300, 186), value="外箱有壓痕"),
                           el("edit", "簽收備註", (120, 360, 300, 386), value="")]}
    assert verify.field_holds(u2, step) is False
