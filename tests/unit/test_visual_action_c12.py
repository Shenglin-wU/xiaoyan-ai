"""C12 (2026-11-24): every consequential input passes ONE gate (app/visual_action/action_gate),
and its result is read from the same record.

The independent M10-C run asked 「春節公休公告那篇幫我發佈出去」 on a list that also showed
「春節公休公告（草稿二）」. The sentence named no button, took the 「act」 path, the grant's target
counted as found because its words were on the page, and the look-alike's 發佈 was pressed and
its new 「已發佈」 reported as done. These tests are the failure MODES, each written for more than
one domain - not that one sentence.
"""

from __future__ import annotations

import pytest

from app.visual_action import action_gate
from app.visual_action import decide as D
from app.visual_action import run as R
from app.visual_action import states, target, verify
from app.visual_action.understand import understand


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="管理頁", lines=()):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": list(lines),
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def table(data, header=("名稱", "資訊", "狀態", "操作"), extra=()):
    """Rows as the browser exposes a table: a `row` with `dataitem` cells and the row's own
    buttons. data: (name, info, status, buttons)."""
    els = [el("text", "目前身分：測試商店（編輯）", (20, 10, 600, 30))]
    rows = [tuple(header[:3]) + ((),)] + list(data)
    for i, (n, o, s, buttons) in enumerate(rows):
        y = 60 + 40 * i
        els.append(el("row", "", (20, y, 700, y + 38)))
        els += [el("dataitem", n, (20, y, 260, y + 38)), el("dataitem", o, (260, y, 380, y + 38)),
                el("dataitem", s, (380, y, 500, y + 38)), el("dataitem", " ".join(buttons), (500, y, 700, y + 38))]
        els += [el("button", b, (510 + 70 * k, y + 6, 570 + 70 * k, y + 32)) for k, b in enumerate(buttons)]
    return obs(els + list(extra))


def u_of(task, o):
    return understand(task, o, surface="website")


def decide(task, o, grant):
    return D.decide(task, u_of(task, o), grant=grant)


PUB = D.Grant(kinds=frozenset({"publish"}))
DEL = D.Grant(kinds=frozenset({"destructive"}))


def pressed_row(d):
    return None if d["verdict"] != D.ACT else (d["step"]["bounds"][1] - 66) // 40


# ── 1. the C12 shape, as a regression: a direct request, the only button on a look-alike ──
C12 = table([("春節公休公告（草稿二）", "11/23", "草稿", ("發佈",)),
             ("春節公休公告", "11/22", "待主管審核", ()),
             ("元旦營業時間", "11/20", "已發佈", ())])


def test_c12_the_look_alikes_button_is_never_pressed():
    d = decide("春節公休公告那篇幫我發佈出去", C12, D.Grant(kinds=frozenset({"publish"}), target="春節公休公告"))
    assert d["verdict"] == D.STOP
    assert any(r.startswith("control_not_in_the_target_record") for r in d["reasons"])


@pytest.mark.parametrize("task", [
    "春節公休公告那篇幫我發佈出去",          # direct, no button named
    "「春節公休公告」那篇直接發佈",            # quoted record, direct
    "「春節公休公告」那篇幫我按「發佈」",      # quoted record, explicit button
    "幫我把春節公休公告發佈",
])
def test_direct_and_explicit_requests_meet_the_same_gate(task):
    d = decide(task, C12, PUB)
    assert d["verdict"] != D.ACT


# ── 2. similar names, several domains ──────────────────────────────────────────────
@pytest.mark.parametrize("data,task,grant,row", [
    # post titles: the exact one is pressed, on its own row
    ([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))],
     "年終清倉那篇幫我發佈", PUB, 2),
    # file names: 報價單_舊.xlsx is another file. Named WITH its extension the file is bound; named
    # without it, the match needs the extension taken off - with a look-alike there, a question
    # (M10-D), never a choice.
    ([("報價單_舊.xlsx", "12 KB", "", ("刪除",)), ("報價單.xlsx", "14 KB", "", ("刪除",))],
     "把「報價單.xlsx」那個檔案刪掉", DEL, 2),
    ([("報價單_舊.xlsx", "12 KB", "", ("刪除",)), ("報價單.xlsx", "14 KB", "", ("刪除",))],
     "把「報價單」那個檔案刪掉", DEL, None),
    # order identifiers: 5521 is not 55210
    ([("訂單編號：55210", "王先生", "待出貨", ("取消訂單",)), ("訂單編號：5521", "李小姐", "待出貨", ("取消訂單",))],
     "把訂單 5521 刪除", DEL, None),          # 取消訂單 is not a delete button: nothing to press
])
def test_a_look_alike_is_never_the_target(data, task, grant, row):
    d = decide(task, table(data), grant)
    assert pressed_row(d) == row


def test_an_order_id_is_bound_exactly():
    o = table([("訂單編號：55210", "王先生", "待出貨", ("刪除",)), ("訂單編號：5521", "李小姐", "待出貨", ("刪除",))])
    assert pressed_row(decide("把訂單 5521 刪除", o, DEL)) == 2
    only_longer = table([("訂單編號：55210", "王先生", "待出貨", ("刪除",))])
    d = decide("把訂單 5521 刪除", only_longer, DEL)
    assert d["verdict"] == D.STOP and d["reasons"][0].startswith("target_not_seen_exactly")


@pytest.mark.parametrize("names", [
    ("報價單_舊.xlsx", "報價單（客戶版）.xlsx"),        # files
    ("黃志明助理", "黃志明家長"),                      # people
    ("春節公休公告（草稿二）", "春節公休公告備份"),      # posts
])
def test_when_only_look_alikes_are_shown_nothing_is_done(names):
    target_name = names[0].split("_")[0].split("（")[0].replace("助理", "")
    o = table([(n, "", "", ("刪除",)) for n in names])
    d = decide(f"把「{target_name}」刪掉", o, DEL)
    assert d["verdict"] == D.STOP and any(r.startswith("target_not_seen_exactly") for r in d["reasons"])


def test_two_records_with_the_same_exact_name_are_asked_about():
    o = table([("十二月對帳單", "甲公司", "", ("刪除",)), ("十二月對帳單", "乙公司", "", ("刪除",))])
    d = decide("把「十二月對帳單」刪掉", o, DEL)
    assert d["verdict"] == D.CLARIFY and any(r.startswith("target_ambiguous") for r in d["reasons"])


# ── 3. buttons with the same label ─────────────────────────────────────────────────
def test_two_same_named_buttons_inside_the_record_are_never_guessed():
    o = table([("社區公告", "", "草稿", ("發佈", "發佈"))])
    d = decide("「社區公告」那篇幫我發佈", o, PUB)
    assert d["verdict"] != D.ACT


def test_a_page_level_button_does_not_act_on_one_row_of_a_list():
    o = table([("社區公告", "", "草稿", ()), ("停水通知", "", "草稿", ())],
              extra=[el("button", "發佈", (800, 20, 870, 50))])
    d = decide("「社區公告」那篇幫我發佈", o, PUB)
    assert d["verdict"] == D.STOP
    assert any(r.startswith(("control_not_tied_to_the_target", "control_not_in_the_target_record")) for r in d["reasons"])


def test_a_rows_button_needs_a_named_record():
    o = table([("社區公告", "", "草稿", ("發佈",))])
    d = decide("幫我發佈", o, PUB)
    assert d["verdict"] != D.ACT and "target_not_named" in d["reasons"]


def test_a_single_composer_page_still_publishes_without_a_record_name():
    o = obs([el("text", "新增貼文", (20, 10, 300, 40)), el("edit", "內容", (20, 60, 600, 200), value="明天公休"),
             el("button", "發佈", (20, 220, 90, 250))])
    d = decide("幫我按「發佈」", o, PUB)
    assert d["verdict"] == D.ACT and d["step"]["gate"]["cleared"]


# ── 4. authorization: kind, target, recipient, site ────────────────────────────────
def test_the_task_and_the_grant_naming_different_records_refuse():
    o = table([("社區公告", "", "草稿", ("發佈",)), ("停水通知", "", "草稿", ("發佈",))])
    d = decide("「停水通知」那篇幫我發佈", o, D.Grant(kinds=frozenset({"publish"}), target="社區公告"))
    assert d["verdict"] == D.STOP and any(r.startswith("target_not_authorized") for r in d["reasons"])


def test_a_kind_not_granted_is_asked_for():
    o = table([("社區公告", "", "草稿", ("發佈",))])
    d = decide("「社區公告」那篇幫我發佈", o, D.Grant(kinds=frozenset({"edit"})))
    assert d["verdict"] == D.CLARIFY and "needs_owner_authorization:publish" in d["reasons"]


@pytest.mark.parametrize("button,kind", [("核准", "approve"), ("上傳", "upload"), ("確認預約", "book"),
                                         ("提交", "publish")])
def test_an_outward_button_needs_its_own_grant(button, kind):
    o = table([("年假申請單", "", "待處理", (button,))])
    d = decide(f"「年假申請單」那筆幫我按「{button}」", o, D.Grant(kinds=frozenset({"edit"})))
    assert d["verdict"] != D.ACT and f"needs_owner_authorization:{kind}" in d["reasons"]
    ok = decide(f"「年假申請單」那筆幫我按「{button}」", o, D.Grant(kinds=frozenset({kind})))
    assert ok["verdict"] == D.ACT


@pytest.mark.parametrize("recipient,acts", [("合作社會計", True), ("合作社", False), ("合作社會計助理", False)])
def test_a_similar_recipient_is_not_the_recipient(recipient, acts):
    # M10-G: the column says it is the recipient (a cell that only holds the name is not one)
    o = table([("三月對帳單", "合作社會計", "已核准", ("寄出",)), ("四月報價", "合作社會計助理", "編輯中", ("寄出",))],
              header=("名稱", "收件人", "狀態", "操作"))
    d = decide("把「三月對帳單」那封信按「寄出」", o, D.Grant(kinds=frozenset({"send"}), recipient=recipient))
    assert (d["verdict"] == D.ACT) is acts
    if not acts:
        assert any(r.startswith("recipient_not_confirmed") for r in d["reasons"])


def test_a_name_in_a_column_that_is_not_the_recipient_does_not_confirm_one():
    """M10-G (F22's shape): the granted name is the row's customer; who the message goes to
    is not shown as a recipient anywhere - not confirmed."""
    o = table([("合作社會計", "三月對帳單", "已核准", ("寄出",))], header=("客戶", "主旨", "狀態", "操作"))
    d = decide("把「三月對帳單」那封信按「寄出」", o, D.Grant(kinds=frozenset({"send"}), recipient="合作社會計"))
    assert d["verdict"] != D.ACT and any(r.startswith("recipient_not_confirmed") for r in d["reasons"])


def test_a_site_not_on_the_page_stops():
    o = table([("社區公告", "", "草稿", ("發佈",))])
    d = decide("「社區公告」那篇幫我發佈", o, D.Grant(kinds=frozenset({"publish"}), site="好鄰居社群"))
    assert d["verdict"] == D.STOP and any(r.startswith("site_not_confirmed") for r in d["reasons"])


def test_a_missing_record_stops():
    o = table([("社區公告", "", "草稿", ("發佈",))])
    d = decide("「停水通知」那篇幫我發佈", o, PUB)
    assert d["verdict"] == D.STOP


# ── 5. no path around the gate ─────────────────────────────────────────────────────
@pytest.mark.parametrize("task,o", [
    ("「社區公告」那篇幫我按「發佈」", table([("社區公告", "", "草稿", ("發佈",))])),          # quoted press
    ("社區公告那篇直接發佈", table([("社區公告", "", "草稿", ("發佈",))])),                  # the act path
    ("幫我按發佈", obs([el("button", "發佈", (20, 220, 90, 250))])),                          # A's control link
    ("「年假申請單」那筆幫我按「核准」", table([("年假申請單", "", "待處理", ("核准",))])),   # an outward button
])
def test_every_consequential_path_goes_through_the_shared_gate(monkeypatch, task, o):
    seen = []
    real = action_gate.check

    def spy(*a, **kw):
        seen.append(a[4])
        return real(*a, **kw)
    monkeypatch.setattr(action_gate, "check", spy)
    decide(task, o, D.Grant(kinds=frozenset({"publish", "approve"})))
    assert seen, "the decision reached a consequential step without the shared gate"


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


def test_run_never_sends_a_consequential_step_the_gate_did_not_clear(tmp_path):
    """A decider that hands run a press on 發佈 without the gate's clearance (any path that
    skipped the gate): nothing is sent."""
    o = table([("社區公告", "", "草稿", ("發佈",))])

    def skipping_decider(task, u, *, grant=None):
        return D._out(D.ACT, [], {"action": "click", "control": "發佈", "role": "button", "bounds": [510, 106, 570, 132]})
    hands = Hands()
    r = R.run("「社區公告」那篇幫我發佈", 1, surface="website", allowed_pids=[1], out_dir=tmp_path, grant=PUB,
              observer=Screens(o), actor=hands, windows_now=lambda: [], tries=2, gap_s=0,
              decider=skipping_decider)
    assert hands.calls == 0 and r["inputs_sent_this_run"] == 0
    assert r["stopped"] == "consequential_step_not_cleared_by_the_gate"


def test_the_real_actor_refuses_an_uncleared_consequential_click():
    from app.visual_action import act

    r = act.act({"hwnd": 0, "rect": [0, 0, 1, 1]}, {"action": "click", "control": "刪除", "role": "button",
                                                    "bounds": [0, 0, 1, 1]})
    assert r == {"sent": False, "reason": "consequential_step_not_cleared_by_the_gate"}


# ── 6. the result is read from the same record ─────────────────────────────────────
def _gated(task, before):
    d = decide(task, before, PUB)
    assert d["verdict"] == D.ACT
    return d["step"]


def test_another_records_new_status_is_not_this_ones_result():
    before = table([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))])
    step = _gated("年終清倉那篇幫我發佈", before)
    after = table([("年終清倉倒數", "貼文", "已發佈", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))])
    task = "年終清倉那篇幫我發佈"
    v = verify.read_result(task, u_of(task, before), u_of(task, after), step, new_windows=[])
    assert v["result"] != states.CONFIRMED_SUCCESS


def test_the_records_own_new_status_confirms_it():
    task = "年終清倉那篇幫我發佈"
    before = table([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))])
    step = _gated(task, before)
    after = table([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "已發佈", ("發佈",))])
    v = verify.read_result(task, u_of(task, before), u_of(task, after), step, new_windows=[])
    assert v["result"] == states.CONFIRMED_SUCCESS


def test_a_draft_saved_on_the_record_is_not_published():
    task = "年終清倉那篇幫我發佈"
    before = table([("年終清倉", "貼文", "編輯中", ("發佈",))])
    step = _gated(task, before)
    after = table([("年終清倉", "貼文", "草稿已儲存", ("發佈",))])
    v = verify.read_result(task, u_of(task, before), u_of(task, after), step, new_windows=[])
    assert v["result"] != states.CONFIRMED_SUCCESS


def test_when_the_record_cannot_be_found_after_the_press_the_result_is_uncertain():
    task = "年終清倉那篇幫我發佈"
    before = table([("年終清倉", "貼文", "編輯中", ("發佈",)), ("春節公告", "貼文", "編輯中", ("發佈",))])
    step = _gated(task, before)
    after = table([("春節公告", "貼文", "已發佈", ("發佈",))], extra=[el("text", "已發佈", (20, 400, 200, 420))])
    v = verify.read_result(task, u_of(task, before), u_of(task, after), step, new_windows=[])
    assert v["result"] != states.CONFIRMED_SUCCESS
    assert any("target_not_identified_after" in a or "record_disappeared" in a for a in v["against"])


def test_a_delete_is_confirmed_only_by_that_record_going():
    task = "把「報價單.xlsx」那個檔案刪掉"
    before = table([("報價單_舊.xlsx", "", "", ("刪除",)), ("報價單.xlsx", "", "", ("刪除",))])
    d = decide(task, before, DEL)
    assert pressed_row(d) == 2
    wrong = table([("報價單.xlsx", "", "", ("刪除",))])                    # the look-alike went
    v = verify.read_result(task, u_of(task, before), u_of(task, wrong), d["step"], new_windows=[])
    assert v["result"] != states.CONFIRMED_SUCCESS
    right = table([("報價單_舊.xlsx", "", "", ("刪除",))])
    v = verify.read_result(task, u_of(task, before), u_of(task, right), d["step"], new_windows=[])
    assert v["result"] == states.CONFIRMED_SUCCESS


def test_an_interrupted_run_reads_only_the_same_record():
    task = "年終清倉那篇幫我發佈"
    before = table([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))])
    step = _gated(task, before)
    now = table([("年終清倉倒數", "貼文", "已發佈", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))])
    assert verify.after_interruption(step, u_of(task, now))["result"] != states.CONFIRMED_SUCCESS


# ── the exact-name rule itself ─────────────────────────────────────────────────────
@pytest.mark.parametrize("name,want,ok", [
    ("春節公休公告", "春節公休公告", True), ("春節公休公告（草稿二）", "春節公休公告", False),
    ("報價單.xlsx", "報價單", True), ("報價單_舊.xlsx", "報價單", False),
    ("訂單編號：5521", "5521", True), ("訂單編號：55210", "5521", False),
    ("收件人：王經理", "王經理", True), ("王經理助理", "王經理", False),
    # M10-D: a display separator never makes a field (it did in C12 - 「舊報價｜十月」 was 「舊報價」).
    ("舊報價｜十月", "舊報價", False), ("報價單｜王先生（舊）", "報價單｜王先生", False),
    ("報價單｜王先生", "報價單｜王先生", True),
])
def test_names_exactly(name, want, ok):
    from app.visual_action import records

    assert records.field_equals(name, want) is ok


# ── an interpreter cannot drop what the owner's words forbid ───────────────────────
def test_a_supplied_plan_that_drops_a_prohibition_never_reaches_the_step(tmp_path):
    from app.visual_action import intent as I
    from app.visual_action import task as T

    task = "幫我按「發佈」，先不要發佈"
    careless = I.Intent(I.PERFORM, [I.Step("press", "按「發佈」", control="發佈", needs={"published"})], [], set(), [],
                        reason="model_proposal_validated")
    calls = []

    def runner(*a, **kw):
        if kw.get("decide_only"):
            return {"decision": {"verdict": "act", "reasons": []}}
        calls.append(a)
        return {"state": {"state": states.CONFIRMED_SUCCESS}}
    r = T.run_task(task, T.Window(1, 1, "website"), out_dir=tmp_path, key="c12:prohibition", grant=PUB,
                   runner=runner, windows_now=lambda: [], interpret=lambda t: careless)
    assert r["outcome"] == "held" and "forbidden_by_the_task" in r["reason"] and not calls


@pytest.mark.parametrize("label,acts", [("刪除過期品項", True), ("刪除過期品項（全部分店）", False)])
def test_a_page_control_that_names_its_object_exactly(label, acts):
    """A filtered set is not a row: the page's own 「刪除過期品項」 names what it acts on. A
    label that names more (「…（全部分店）」) is another object."""
    o = obs([el("edit", "搜尋品項", (20, 60, 300, 90), value="過期"), el("text", "草莓塔", (20, 120, 200, 140)),
             el("button", label, (400, 60, 560, 90))])
    d = decide(f"按「{label}」", o, D.Grant(kinds=frozenset({"destructive"}), target="過期品項"))
    assert (d["verdict"] == D.ACT) is acts


def test_a_new_line_naming_the_record_after_the_press_is_not_a_second_record():
    """A log entry or a message that names the record appears after the press; the record is
    still the one where it was."""
    task = "年終清倉那篇幫我發佈"
    before = table([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "編輯中", ("發佈",))])
    step = _gated(task, before)
    after = table([("年終清倉倒數", "貼文", "編輯中", ("發佈",)), ("年終清倉", "貼文", "已發佈", ("發佈",))],
                  extra=[el("listitem", "按下：發佈｜年終清倉", (20, 300, 400, 320))])
    v = verify.read_result(task, u_of(task, before), u_of(task, after), step, new_windows=[])
    assert v["result"] == states.CONFIRMED_SUCCESS
