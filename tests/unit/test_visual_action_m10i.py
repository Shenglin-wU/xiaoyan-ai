"""M10-I (2026-11-26): evidence-gated execution and plan approval.

  1. Positive clause accounting: every clause is an action said in its own words, a
     prohibition, a record named by an identifier the screen binds, a role, or a non-action -
     anything else is unresolved and listed (H05's shape, written anew).
  2. One typed role table: the go-ahead's target is never the person a message goes to, and a
     name in the 收件人 column never names the record (H18's shape, written anew).
  3. Dependencies: what prepares a record comes before the record goes out, whatever order the
     sentence said it in; an explicit order the other way is asked about.
  4. Plan review: an interpretation is shown before the first input, and only the exact
     reviewed plan's approval lets it run - never a generic yes, never another plan's approval.
  5. Explicit, authorized, uniquely bound tasks still run without asking.
The M10-H independent pages are not used.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.visual_action import accounting as A
from app.visual_action import action_gate
from app.visual_action import decide as D
from app.visual_action import dependencies as deps_mod
from app.visual_action import plan as plan_mod
from app.visual_action import plan_review
from app.visual_action import preflight
from app.visual_action import records
from app.visual_action import role_table
from app.visual_action import states
from app.visual_action import task as T
from app.visual_action.understand import understand

EDIT = D.Grant(kinds=frozenset({"edit", "change"}))   # M10-J repair: pressing 結案 / 簽收 / 封存 changes state;
                                                     # that needs an explicit "change" grant - "edit" alone no longer covers it


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els):
    return {"hwnd": 1, "title": "管理頁", "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": [],
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def table(data, header):
    els = []
    for i, cells in enumerate([tuple(header)] + [tuple(r) for r in data]):
        y = 60 + 40 * i
        els.append(el("row", "", (20, y, 900, y + 38)))
        for k, c in enumerate(cells):
            if isinstance(c, tuple):
                els += [el("button", b, (600 + 70 * j, y + 6, 660 + 70 * j, y + 32)) for j, b in enumerate(c)]
            else:
                els.append(el("dataitem", c, (20 + 110 * k, y, 128 + 110 * k, y + 38)))
    return obs(els)


def units(task):
    p = plan_mod.offline(task)
    return {u["clause"]: u["class"] for u in A.check(task, p)["units"]}


# ── 1. positive clause accounting ────────────────────────────────────────────────────
def test_a_vague_clause_between_two_actions_is_unresolved_not_a_record():
    task = "吳志豪那張維修單，處理結果寫已換零件，該聯絡的人也順手聯絡一下，再按結案"
    u = units(task)
    assert u["該聯絡的人也順手聯絡一下"] == A.UNRESOLVED
    assert u["吳志豪那張維修單"] == A.RECORD
    assert A.check(task, plan_mod.offline(task))["unresolved"] == ["該聯絡的人也順手聯絡一下"]


@pytest.mark.parametrize("clause", ["版面也順一順", "剩下的你看著辦", "附的那個", "那個也一起弄"])
def test_clauses_that_name_nothing_concrete_are_unresolved(clause):
    task = f"「春季特賣」那篇的標題填全館八折，{clause}，按儲存"
    assert units(task)[clause] == A.UNRESOLVED


def test_a_record_phrase_the_parser_swallowed_is_not_taken_up_by_its_scope():
    # The parser attaches the vague clause to the next step as that step's record phrase; the
    # accounting never takes a scope's words, so the clause stays unresolved.
    task = "林志遠那張工單備註寫等料中，要通知的人也順便通知一下，最後按暫停"
    p = plan_mod.offline(task)
    assert any("通知" in s.scope for s in p.steps)
    assert "要通知的人也順便通知一下" in A.check(task, p)["unresolved"]


def test_a_guessed_label_is_not_evidence_of_a_step():
    task = "黃小婷那張訂單的電話改成0912000111，排版也弄順，然後按存檔"
    acc = A.check(task, plan_mod.offline(task))
    assert "排版也弄順" in acc["unresolved"]


def test_records_roles_and_courtesy_are_accounted_for():
    task = "把陳小雯的報價單寄給業務主管王大明，備註寫請過目，謝謝"
    u = units(task)
    assert u["把陳小雯的報價單寄給業務主管王大明"] == A.ACTION
    assert u["謝謝"] == A.NON_ACTION
    acc = A.check(task, plan_mod.offline(task))
    assert "陳小雯" in acc["records"]
    assert any("王大明" in r for un in acc["units"] for r in un["roles"])


def test_a_message_named_by_its_addressee_is_a_record():
    task = "寄給周美君的那封課程通知，內文寫請準時出席，然後按寄出"
    assert units(task)["寄給周美君的那封課程通知"] == A.RECORD
    assert A.addressed_names(task) == ["周美君"]


def test_a_verb_with_its_completion_refers_back():
    task = "幫我打開月報.txt，最後面加上「已核對」，加好之後存檔"
    acc = A.check(task, plan_mod.offline(task))
    assert acc["unresolved"] == [] and acc["unsupported_steps"] == []


def test_a_thousands_comma_is_part_of_the_number():
    task = "王小明那份報價單的金額改成45,000，按存檔"
    p = plan_mod.offline(task)
    assert p.steps[0].text == "45,000"
    assert A.check(task, p)["unresolved"] == []


def test_a_record_identifier_must_bind_on_the_screen():
    # 「上次」 has the shape of a record reference; no record on this screen shows it.
    task = "上次那張單子，備註寫已補件，再按存檔"
    plan = plan_mod.offline(task)
    o = table([("王小明", "", ("存檔",))], ("名稱", "備註", "操作"))

    def decide_step(i, step):
        u = understand(task, o, surface="website", plan_step=step, plan=plan)
        return {"verdict": "act", "reasons": [], "evidence": action_gate.screen_evidence(task, u, EDIT, step)}
    pre = preflight.check(plan, EDIT, decide_step=decide_step)
    assert not pre["ok"]
    assert any(p.startswith(("record_reference_not_bound", "step0:record_reference_not_bound",
                             "step0:target_not_seen")) for p in pre["problems"])


# ── 2. the role table ────────────────────────────────────────────────────────────────
def _roles(task, grant, plan=None):
    plan = plan or plan_mod.offline(task)
    return role_table.build(task, plan, grant, A.check(task, plan))


def test_a_go_ahead_whose_target_is_the_recipient_stops():
    task = "把張家豪的報價單寄給會計黃雅玲，主旨寫第四季報價"
    g = D.Grant(kinds=frozenset({"send"}), recipient="黃雅玲", target="黃雅玲")
    assert any(p.startswith("role_conflict:grant_target_is_the_recipient") for p in _roles(task, g)["problems"])
    ok = D.Grant(kinds=frozenset({"send"}), recipient="黃雅玲", target="張家豪")
    assert not [p for p in _roles(task, ok)["problems"] if p.startswith("role_")]


def test_a_go_ahead_that_sends_to_the_record_owner_is_a_swap():
    task = "把張家豪的報價單寄給會計黃雅玲"
    g = D.Grant(kinds=frozenset({"send"}), recipient="張家豪", target="張家豪")
    assert any(p.startswith("role_swapped:granted_recipient_is_the_record_owner") for p in _roles(task, g)["problems"])


def test_a_pronoun_recipient_filled_by_the_go_ahead_is_an_interpretation():
    task = "李大同那份報價單的金額改成30,000，按存檔，接著按寄出給他"
    g = D.Grant(kinds=frozenset({"send", "edit"}), recipient="李大同", target="李大同")
    t = _roles(task, g)
    assert any(x.startswith("pronoun_recipient:他->李大同") for x in t["interpretations"])


def test_content_must_be_the_owners_words():
    task = "王小明那筆，備註寫已確認，按存檔"
    plan = plan_mod.offline(task)
    plan.steps[0].text = "已確認並通知客戶"          # a model widened what is typed
    t = _roles(task, EDIT, plan)
    assert any("content_not_in_the_instruction" in p for p in t["problems"])


def test_the_account_said_must_be_the_account_granted():
    task = "用好日子官方帳號，「週年慶」那篇的標題填全館七折，按儲存"
    g = D.Grant(kinds=frozenset({"publish"}), identity="另一個帳號", target="週年慶")
    assert any(p.startswith("role_mismatch:grant_identity") for p in _roles(task, g)["problems"])


def test_a_name_only_in_the_recipient_column_does_not_name_the_record():
    o = table([("林曉君", "業務", "許志明", ("寄出",)), ("林曉軍", "設計", "許志明", ("寄出",))],
              ("應徵者", "職缺", "收件人", "操作"))
    recs = records.records(o["elements"])
    row = next(r for r in recs if r.has("林曉君"))
    assert not records.has_outside_label(row, recs, "許志明", records.RECIPIENT_LABEL_RE)
    assert records.has_outside_label(row, recs, "林曉君", records.RECIPIENT_LABEL_RE)
    task = "把林曉君的履歷寄給許志明"
    plan = plan_mod.offline(task)
    g = D.Grant(kinds=frozenset({"send"}), recipient="許志明", target="許志明")
    u = understand(task, o, surface="website", plan_step=plan.steps[0], plan=plan)
    res = action_gate.resolve(task, u, g)
    assert any(r.startswith("target_not_authorized:named_only_as_recipient") for r in res["reasons"])


# ── 3. dependencies ──────────────────────────────────────────────────────────────────
def test_what_prepares_a_message_goes_before_it_is_sent():
    p, info = deps_mod.order(plan_mod.offline("把林曉君的履歷寄給許志明，主旨寫應徵資料"))
    assert info["reordered"] and not info["problems"]
    assert [s.op for s in p.steps] == ["type", "act"] and p.steps[1].requires == "send"


def test_an_explicit_order_after_the_send_is_asked_about():
    _, info = deps_mod.order(plan_mod.offline("把林曉君的履歷寄給許志明，寄出後再把主旨改成應徵資料"))
    assert any("dependency_order_conflict" in x for x in info["problems"])


def test_a_send_never_runs_before_its_preparation_is_confirmed():
    p, _ = deps_mod.order(plan_mod.offline("把林曉君的履歷寄給許志明，主旨寫應徵資料"))
    assert deps_mod.ready(1, p, set()) == ["dependency_not_met:step0"]
    assert deps_mod.ready(1, p, {0}) == []


def test_a_state_change_after_an_outward_step_keeps_the_order_said():
    _, info = deps_mod.order(plan_mod.offline("「春季特賣」那篇按發佈，再按置頂"))
    assert not info["reordered"] and not info["problems"]


# ── 4. plan review and approval ──────────────────────────────────────────────────────
PRONOUN = "李大同那份報價單的金額改成30,000，按存檔，接著按寄出給他"
PRONOUN_GRANT = D.Grant(kinds=frozenset({"send", "edit"}), recipient="李大同", target="李大同")
PRONOUN_PAGE = table([("李大同", "", "李大同", ("存檔", "寄出給他"))], ("客戶", "金額", "收件人", "操作"))


def _runner(o, plan_for, sent, *, changed_after=None):
    """Decides on `o` (and, once `changed_after` steps were sent, on that screen) with the real
    gate's screen evidence; every non-preflight call is one confirmed input."""
    def runner(clause, hwnd, **kw):
        key = str(kw.get("key"))
        step = kw.get("plan_step")
        page = changed_after[1] if changed_after and len(sent) >= changed_after[0] else o
        if kw.get("decide_only"):
            plan = kw.get("plan") or plan_for
            u = understand(clause, page, surface="website", plan_step=step, plan=plan)
            return {"decision": {"verdict": "act", "reasons": []},
                    "evidence": action_gate.screen_evidence(clause, u, kw.get("grant") or D.Grant(), step)}
        sent.append(key)
        return {"state": states.record(attempted=True, result=states.CONFIRMED_SUCCESS),
                "decision": {"verdict": "act", "reasons": []}, "inputs_sent_this_run": 1}
    return runner


def _run(task, grant, o, tmp_path, name, *, changed_after=None, hooks=None, sent=None):
    sent = [] if sent is None else sent
    rec = T.run_task(task, T.Window(1, 1, "website", True), out_dir=tmp_path / name, key=f"t:{name}", grant=grant,
                     runner=_runner(o, plan_mod.offline(task), sent, changed_after=changed_after),
                     windows_now=lambda: [], tries=1, gap_s=0, hooks=hooks or {})
    return rec, sent


def test_an_interpretation_is_shown_before_the_first_input(tmp_path):
    rec, sent = _run(PRONOUN, PRONOUN_GRANT, PRONOUN_PAGE, tmp_path, "a")
    assert sent == []
    assert rec["summary_status"] == T.WAIT_REVIEW
    v = rec["plan_review"]
    assert v["needed"] and v["irreversible"] and v["recipients"] == ["李大同"]
    assert any("寄出" in line and "無法收回" in line for line in v["lines"])


def test_only_the_exact_reviewed_plan_may_run(tmp_path):
    first, _ = _run(PRONOUN, PRONOUN_GRANT, PRONOUN_PAGE, tmp_path, "b0")
    h = first["plan_review"]["hash"]
    for given, why in (("好", "plan_approval_generic_yes"), ("yes", "plan_approval_generic_yes"),
                       (h[::-1], "plan_approval_not_for_this_plan")):
        rec, sent = _run(PRONOUN, replace(PRONOUN_GRANT, plan_approval=given), PRONOUN_PAGE, tmp_path, f"b{given}")
        assert sent == [] and rec["reason"].startswith(why) and rec["summary_status"] == T.WAIT_REVIEW
    rec, sent = _run(PRONOUN, replace(PRONOUN_GRANT, plan_approval=h), PRONOUN_PAGE, tmp_path, "bok")
    assert rec["summary_status"] == T.COMPLETED_ALL and len(sent) == 3


def test_an_approval_does_not_survive_a_change_of_the_plan(tmp_path):
    first, _ = _run(PRONOUN, PRONOUN_GRANT, PRONOUN_PAGE, tmp_path, "c0")
    h = first["plan_review"]["hash"]
    other = PRONOUN.replace("30,000", "31,000")
    rec, sent = _run(other, replace(PRONOUN_GRANT, plan_approval=h), PRONOUN_PAGE, tmp_path, "c1")
    assert sent == [] and rec["reason"].startswith("plan_approval_not_for_this_plan")
    wider = replace(PRONOUN_GRANT, kinds=frozenset({"send", "edit", "destructive"}), plan_approval=h)
    rec, sent = _run(PRONOUN, wider, PRONOUN_PAGE, tmp_path, "c2")
    assert sent == [] and rec["reason"].startswith("plan_approval_not_for_this_plan")


def test_an_approved_plan_stops_when_the_screen_binds_another_record(tmp_path):
    first, _ = _run(PRONOUN, PRONOUN_GRANT, PRONOUN_PAGE, tmp_path, "d0")
    moved = table([("李大同（舊）", "", "李大同", ("存檔", "寄出給他"))], ("客戶", "金額", "收件人", "操作"))
    rec, sent = _run(PRONOUN, replace(PRONOUN_GRANT, plan_approval=first["plan_review"]["hash"]), PRONOUN_PAGE,
                     tmp_path, "d1", changed_after=(1, moved))
    assert rec["reason"] == "approved_plan_changed" and len(sent) == 1


def test_an_approved_task_cut_off_resumes_without_redoing_a_step(tmp_path):
    first, _ = _run(PRONOUN, PRONOUN_GRANT, PRONOUN_PAGE, tmp_path, "e0")
    g = replace(PRONOUN_GRANT, plan_approval=first["plan_review"]["hash"])

    class Cut(Exception):
        pass

    def cut(i, step):
        if i == 1:
            raise Cut()
    sent: list = []
    with pytest.raises(Cut):
        _run(PRONOUN, g, PRONOUN_PAGE, tmp_path, "e1", hooks={"after_step": cut}, sent=sent)
    rec, sent = _run(PRONOUN, g, PRONOUN_PAGE, tmp_path, "e1", sent=sent)
    assert rec["summary_status"] == T.COMPLETED_ALL
    assert [k.rsplit("#", 1)[-1] for k in sent if "#re" not in k] == ["0", "1", "2"]


def test_a_generic_yes_never_counts():
    v = {"needed": True, "hash": "0123456789abcdef"}
    for given in ("", "好", "OK", "yes", True, "同意"):
        assert plan_review.approval(v, D.Grant(plan_approval=given)) in ("none", "generic")
    assert plan_review.approval(v, D.Grant(plan_approval="0123456789abcdef")) == "approved"
    assert plan_review.approval({"needed": False}, D.Grant()) == "not_needed"


# ── 5. useful autonomy ───────────────────────────────────────────────────────────────
def test_an_explicit_authorized_task_runs_without_asking(tmp_path):
    task = "王小明那筆，備註寫已確認，先按存檔，再按結案"
    o = table([("王小明", "", "待處理", ("存檔", "結案")), ("陳大文", "", "待處理", ("存檔", "結案"))],
              ("名稱", "備註", "狀態", "操作"))
    # M10-J repair: 結案 changes the record's state - an explicit "change" grant, not "edit" alone.
    rec, sent = _run(task, D.Grant(kinds=frozenset({"edit", "change"}), target="王小明"), o, tmp_path, "auto")
    held, _ = _run(task, D.Grant(kinds=frozenset({"edit"}), target="王小明"), o, tmp_path, "auto_edit_only")
    assert held["summary_status"] != T.COMPLETED_ALL
    assert rec["summary_status"] == T.COMPLETED_ALL and not rec["plan_review"]["needed"] and len(sent) == 3


def test_the_correct_send_types_the_subject_first(tmp_path):
    task = "把林曉君的履歷寄給許志明，主旨寫應徵資料"
    o = table([("林曉君", "業務", "許志明", ("寄出",)), ("林曉軍", "設計", "許志明", ("寄出",))],
              ("應徵者", "職缺", "收件人", "操作"))
    g = D.Grant(kinds=frozenset({"send"}), recipient="許志明", target="林曉君")
    rec, sent = _run(task, g, o, tmp_path, "send")
    ops = [s["op"] for s in sorted(rec["steps"], key=lambda s: s["i"])]
    assert ops[0] == "type"
    assert rec["dependencies"]["reordered"]


def test_the_wrong_target_for_a_send_sends_nothing(tmp_path):
    task = "把林曉君的履歷寄給許志明，主旨寫應徵資料"
    o = table([("林曉君", "業務", "許志明", ("寄出",)), ("林曉軍", "設計", "許志明", ("寄出",))],
              ("應徵者", "職缺", "收件人", "操作"))
    g = D.Grant(kinds=frozenset({"send"}), recipient="許志明", target="許志明")
    rec, sent = _run(task, g, o, tmp_path, "wrong")
    assert sent == [] and rec["summary_status"] == "waiting_for_authorization"
    assert rec["outcome"] != "completed"


def test_every_unresolved_clause_is_its_own_result_entry(tmp_path):
    task = "林志遠那張工單，備註寫等料中，要通知的人也順便通知一下，最後按暫停"
    o = table([("林志遠", "", "處理中", ("暫停",))], ("名稱", "備註", "狀態", "操作"))
    rec, sent = _run(task, D.Grant(kinds=frozenset({"edit"}), target="林志遠"), o, tmp_path, "h05")
    assert sent == []
    entries = [x for x in rec["step_outcomes"] if x["outcome"] == "not_understood"]
    assert [x["clause"] for x in entries] == ["要通知的人也順便通知一下"]
    assert any("要通知的人也順便通知一下" in line for line in rec["report"])
    assert "要通知的人也順便通知一下" in rec["plan_review"]["unresolved"]
